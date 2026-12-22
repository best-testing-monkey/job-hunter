import threading
from datetime import datetime, timezone
import jobstore
from jobstore import files
from flask import Blueprint, jsonify, send_file, render_template, g, current_app, request, redirect, url_for, abort
from webapp import db, matcher, jobs, travel

bp = Blueprint("main", __name__)


def get_db():
    if "db" not in g:
        g.db = db.get_connection(current_app.config["DATABASE"])
        db.init_db(g.db)
    return g.db


@bp.teardown_app_request
def close_db(error):
    db_conn = g.pop("db", None)
    if isinstance(db_conn, jobstore.Database):
        jobstore.release()
    elif db_conn is not None:
        db_conn.close()


@bp.route("/health", methods=["GET"])
def health() -> dict:
    return jsonify({"status": "ok"})


@bp.route("/theme-preview", methods=["GET"])
def theme_preview():
    return render_template("theme_preview.html")


@bp.route("/", methods=["GET"])
def resume_list():
    conn = get_db()
    travel_filter = request.args.get("travel_filter", "1") != "0"
    resumes = db.list_resumes(conn)
    resume_match_data = {}
    state_of = jobs.stale_checker()
    for resume in resumes:
        live = [
            m for m in db.get_matches(conn, resume["id"])
            if state_of(m["job_file"])[0] == "live"
        ]
        rows, _, _ = travel.apply_travel(resume, live, travel_filter)
        resume_match_data[resume["id"]] = [
            {"score": m["score"], "status": m["status"], "job_posted": m["job_posted"]}
            for m, _info in rows
        ]
    return render_template("resumes.html", resumes=resumes, resume_match_data=resume_match_data)


@bp.route("/resumes/new", methods=["GET"])
def new_resume():
    return render_template("resume_new.html")


@bp.route("/resumes/<int:resume_id>", methods=["GET"])
def resume_detail(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    return _render_detail(conn, resume, request.args.get("travel_filter", "1") != "0",
                          travel_error=request.args.get("travel_error"))


def _render_detail(conn, resume, travel_filter, status=200, **extra):
    live_matches = []
    stale_matches = []
    state_of = jobs.stale_checker()
    for m in db.get_matches(conn, resume["id"]):
        state, since = state_of(m["job_file"])
        if state == "live":
            live_matches.append(m)
        elif state == "stale":
            stale_matches.append({"match": m, "since": since.isoformat()})
    live_rows, hidden_count, travel_warning = travel.apply_travel(resume, live_matches, travel_filter)
    stale_rows, _, _ = travel.apply_travel(resume, [s["match"] for s in stale_matches], False)
    stale_matches = [
        {"match": m, "since": s["since"], "travel": info}
        for s, (m, info) in zip(stale_matches, stale_rows)
    ]
    travel_active = bool(resume["home_city"]) and resume["max_travel_minutes"] is not None
    return render_template(
        "resume_detail.html",
        resume=resume,
        live_matches=live_rows,
        stale_matches=stale_matches,
        hidden_count=hidden_count,
        travel_warning=travel_warning,
        travel_filter=travel_filter,
        travel_active=travel_active,
        **extra,
    ), status


@bp.route("/resumes/<int:resume_id>/travel", methods=["POST"])
def save_travel_settings(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    home = request.form.get("home_city", "").strip()
    max_raw = request.form.get("max_travel_minutes", "").strip()
    mode = request.form.get("travel_mode", "car")
    error = None
    max_min = None
    if mode not in ("car", "transit"):
        error = "Travel mode must be car or transit."
    elif bool(home) != bool(max_raw):
        error = "Set both home city and max travel time, or leave both blank to disable."
    elif home:
        if not max_raw.isdigit() or not (1 <= int(max_raw) <= 1440):
            error = "Max travel time must be a whole number of minutes between 1 and 1440."
        elif travel.geo.resolve_location(home) is None:
            error = f"Unknown city '{home}'."
        else:
            max_min = int(max_raw)
    if error:
        return _render_detail(conn, resume, True, status=400, travel_error=error,
                              form_home=home, form_max=max_raw, form_mode=mode)
    db.set_travel_settings(conn, resume_id, home or None, max_min, mode)
    return redirect(url_for("main.resume_detail", resume_id=resume_id))


# Resumes with a rematch thread alive in *this* process. The DB flag alone can't
# guard against double starts: a killed server leaves it set forever, and the
# matcher is not thread-safe, so a second concurrent run for one resume is unsafe.
_ACTIVE_REMATCHES: set[int] = set()
_ACTIVE_LOCK = threading.Lock()


def _run_rematch(resume_id: int, resume_file_path: str, db_path: str) -> None:
    conn = db.get_connection(db_path)
    try:
        results = matcher.run_embed_match(resume_file_path)
        if jobstore.is_remote():
            files.prefetch("jobs")  # one bulk read instead of one per match
        for result in results:
            job_file = result["job_file"]
            score = result["score"]
            job_info = jobs.parse_job_file(job_file)
            site = jobs.site_name_for(job_file)
            computed_at = datetime.now(timezone.utc).isoformat()
            db.upsert_match(
                conn,
                resume_id=resume_id,
                job_file=job_file,
                title=job_info.get("title"),
                site=site,
                location=job_info.get("location"),
                workplace=job_info.get("workplace"),
                source_url=job_info.get("source"),
                score=score,
                computed_at=computed_at,
                job_posted=job_info.get("posted"),
            )
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_REMATCHES.discard(resume_id)
        db.set_rematch_running(conn, resume_id, False)
        if isinstance(conn, jobstore.Database):
            files.forget()
            jobstore.release()
        else:
            conn.close()


@bp.route("/resumes/<int:resume_id>/rematch", methods=["POST"])
def rematch_resume(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    with _ACTIVE_LOCK:
        if resume_id in _ACTIVE_REMATCHES:
            return redirect(url_for("main.resume_detail", resume_id=resume_id))
        _ACTIVE_REMATCHES.add(resume_id)
    db.set_rematch_running(conn, resume_id, True)
    try:
        thread = threading.Thread(
            target=_run_rematch,
            args=(resume_id, resume["file_path"], current_app.config["DATABASE"]),
            daemon=True,
        )
        thread.start()
    except Exception:
        with _ACTIVE_LOCK:
            _ACTIVE_REMATCHES.discard(resume_id)
        db.set_rematch_running(conn, resume_id, False)
        raise
    return redirect(url_for("main.resume_detail", resume_id=resume_id))


@bp.route("/resumes/<int:resume_id>/rematch-status", methods=["GET"])
def rematch_status(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    return jsonify({"running": bool(resume["rematch_running"])})


@bp.route("/resumes/<int:resume_id>/edit", methods=["GET"])
def edit_resume_get(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    return render_template("resume_edit.html", resume=resume)


@bp.route("/resumes/<int:resume_id>/edit", methods=["POST"])
def edit_resume_post(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    name = request.form["name"]
    content = request.form["content"]
    if not name.strip() or not content.strip():
        return render_template(
            "resume_edit.html",
            resume=resume,
            name=name,
            content=content,
            error="Resume name and content cannot be blank or whitespace only.",
        )
    db.update_resume(conn, resume_id, name, content)
    return redirect(url_for("main.resume_detail", resume_id=resume_id))


@bp.route("/resumes/<int:resume_id>/delete", methods=["POST"])
def delete_resume(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    db.delete_resume(conn, resume_id)
    return redirect(url_for("main.resume_list"))


@bp.route("/matches/<int:match_id>/status", methods=["POST"])
def update_match_status_route(match_id):
    conn = get_db()
    match = db.get_match(conn, match_id)
    if match is None:
        abort(404)
    state, _ = jobs.job_stale_state(match["job_file"])
    if state == "hidden":
        abort(404)
    if state == "stale":
        abort(409)
    status = request.form["status"]
    try:
        db.update_match_status(conn, match_id, status)
    except ValueError:
        abort(400)
    return redirect(url_for("main.resume_detail", resume_id=match["resume_id"]))


@bp.route("/jobs/<int:match_id>", methods=["GET"])
def job_detail(match_id):
    conn = get_db()
    match = db.get_match(conn, match_id)
    if match is None:
        abort(404)
    state, since = jobs.job_stale_state(match["job_file"])
    if state == "hidden":
        abort(404)

    job_info = jobs.parse_job_file(match["job_file"])
    description = jobs.get_job_description(match["job_file"])
    description_html = jobs.render_description_html(description)
    source_url = job_info.get("source") or match["source_url"]

    return render_template(
        "job_detail.html",
        title=match["title"],
        site=match["site"],
        location=match["location"],
        workplace=match["workplace"],
        source=source_url,
        description_html=description_html,
        match_id=match_id,
        stale_since=since.isoformat() if state == "stale" else None,
        has_screenshot=jobs.screenshot_path_for(match["job_file"]) is not None,
    )


@bp.route("/jobs/<int:match_id>/screenshot", methods=["GET"])
def job_screenshot(match_id):
    match = db.get_match(get_db(), match_id)
    if match is None:
        abort(404)
    if jobs.job_stale_state(match["job_file"])[0] == "hidden":
        abort(404)
    path = jobs.screenshot_path_for(match["job_file"])
    if path is None:
        abort(404)
    if isinstance(path, jobstore.DbPath):
        return send_file(path.open("rb"), mimetype="image/png")
    return send_file(path, mimetype="image/png")


@bp.route("/resumes", methods=["POST"])
def register_resume_route():
    name = request.form["name"]
    content = request.form["content"]
    if not name.strip() or not content.strip():
        return render_template(
            "resume_new.html",
            name=name,
            content=content,
            error="Resume name and content cannot be blank or whitespace only.",
        )
    conn = get_db()
    resume_id = db.create_resume(conn, current_app.config["RESUMES_DIR"], name, content)
    return redirect(url_for("main.resume_detail", resume_id=resume_id))
