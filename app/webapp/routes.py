import json
import threading
import jobstore
from flask import Blueprint, jsonify, send_file, render_template, g, current_app, request, redirect, url_for, abort
from webapp import db, jobs, service, travel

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
        rows, _ = travel.rank(resume, live, travel_filter)
        resume_match_data[resume["id"]] = [
            {"score": info["rank_score"], "status": m["status"], "job_posted": m["job_posted"]}
            for m, info in rows
        ]
    return render_template("resumes.html", resumes=resumes, resume_match_data=resume_match_data,
                           fetch_error=request.args.get("fetch_error"))


# A fetch is the same background run that the command line and MCP start.
@bp.route("/fetch", methods=["POST"])
def start_fetch():
    try:
        service.fetch_start()
    except service.ServiceError as exc:
        return redirect(url_for("main.resume_list", fetch_error=str(exc)))
    return redirect(url_for("main.resume_list"))


@bp.route("/fetch/cancel", methods=["POST"])
def cancel_fetch():
    try:
        service.fetch_cancel()
    except service.ServiceError as exc:
        return redirect(url_for("main.resume_list", fetch_error=str(exc)))
    return redirect(url_for("main.resume_list"))


@bp.route("/fetch/status", methods=["GET"])
def fetch_status():
    return jsonify(service.fetch_status())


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


@bp.route("/shortlists", methods=["GET"])
def overview_page():
    wanted = request.args.get("verdict", "")
    if wanted not in (*service.VERDICTS, "none"):
        wanted = ""
    groups = []
    for resume, rows in service.overview(get_db()):
        for rank, row in enumerate(rows, 1):
            row["rank"] = rank
        if wanted:
            rows = [r for r in rows if (r["verdict"] or "none") == wanted]
        groups.append((resume, rows))
    return render_template("overview.html", groups=groups, wanted=wanted)


@bp.route("/matches/<int:match_id>/tip", methods=["GET"])
def tip_page(match_id):
    conn = get_db()
    match = db.get_match(conn, match_id)
    if match is None:
        abort(404)
    try:
        mail = service.tip(conn, match_id)
    except service.ServiceError:
        abort(409)
    link = service.mailto(mail["to"], mail["subject"], mail["body"]) if mail["to"] else None
    return render_template("tip.html", mail=mail, link=link, match=match,
                           resume=db.get_resume(conn, match["resume_id"]))


def _details_from_form() -> tuple[dict, str | None]:
    """The optional owner details in the submitted form, and what is wrong with them."""
    details = {c: request.form.get(c) for c in (*db.CONTACT_COLUMNS, "top_n")}
    return details, service.check_details(details)


def _render_detail(conn, resume, travel_filter, status=200, **extra):
    live_matches = []
    stale_matches = []
    expired_matches = []
    state_of = jobs.stale_checker()
    for m in db.get_matches(conn, resume["id"]):
        state, since = state_of(m["job_file"])
        if state == "live":
            live_matches.append(m)
        elif state == "stale":
            stale_matches.append({"match": m, "since": since.isoformat()})
        elif state == "expired":
            expired_matches.append({"match": m, "since": since.isoformat()})
    live_rows, travel_warning = travel.rank(resume, live_matches, travel_filter)
    since = {s["match"]["id"]: s["since"] for s in stale_matches}
    stale_rows, _ = travel.rank(resume, [s["match"] for s in stale_matches], travel_filter)
    stale_matches = [
        {"match": m, "since": since[m["id"]], "travel": info} for m, info in stale_rows
    ]
    wanted = travel.settings(resume)
    return render_template(
        "resume_detail.html",
        resume=resume,
        live_matches=live_rows,
        stale_matches=stale_matches,
        expired_matches=expired_matches,
        show_expired=request.args.get("expired") == "1",
        wanted=wanted,
        lowered=sum(info["location_fit"] in (travel.UNKNOWN, travel.MISFIT) for _, info in live_rows),
        travel_warning=travel_warning,
        travel_filter=travel_filter,
        travel_active=travel.is_set(wanted),
        **extra,
    ), status


@bp.route("/resumes/<int:resume_id>/shortlist", methods=["GET"])
def shortlist_page(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    top = max(1, min(request.args.get("top", resume["top_n"] or 50, type=int), 500))
    wanted = request.args.get("verdict", "")
    rows = service.shortlist(conn, resume, top)
    for rank, row in enumerate(rows, 1):
        row["rank"] = rank
    counts = {v: sum(r["verdict"] == v for r in rows) for v in service.VERDICTS}
    counts["none"] = sum(r["verdict"] is None for r in rows)
    if wanted in counts:
        rows = [r for r in rows if (r["verdict"] or "none") == wanted]
    else:
        wanted = ""
    return render_template("shortlist.html", resume=resume, rows=rows, top=top,
                           wanted=wanted, counts=counts)


@bp.route("/resumes/<int:resume_id>/travel", methods=["POST"])
def save_travel_settings(resume_id):
    conn = get_db()
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        abort(404)
    form = request.form
    settings = {
        "home_city": form.get("home_city", "").strip(),
        "max_travel_minutes": form.get("max_travel_minutes", "").strip(),
        "travel_mode": form.get("travel_mode", "car"),
        "netherlands_or_remote": "yes" if "nl_or_remote" in form else "no",
    }
    # A hidden "no" precedes the box, so an unticked one is told from an absent one.
    if "accepts_remote" in form:
        settings["accepts_remote"] = form.getlist("accepts_remote")[-1]
    for name in ("tz_min", "tz_max"):
        if name in form:
            settings[name] = form[name].strip()
    error = None
    if bool(settings["home_city"]) != bool(settings["max_travel_minutes"]) \
            and settings["max_travel_minutes"] != "0":
        error = "Set both home city and max travel time, or leave both blank to disable."
    else:
        try:
            service.set_location(conn, resume_id, **settings)
        except service.ServiceError as exc:
            error = str(exc)
    if error:
        return _render_detail(conn, resume, True, status=400, travel_error=error,
                              form_home=settings["home_city"],
                              form_max=settings["max_travel_minutes"],
                              form_mode=settings["travel_mode"])
    return redirect(url_for("main.resume_detail", resume_id=resume_id))


# Resumes with a rematch thread alive in *this* process. The DB flag alone can't
# guard against double starts: a killed server leaves it set forever, and the
# matcher is not thread-safe, so a second concurrent run for one resume is unsafe.
_ACTIVE_REMATCHES: set[int] = set()
_ACTIVE_LOCK = threading.Lock()


def _run_rematch(resume_id: int, db_path: str) -> None:
    conn = db.get_connection(db_path)
    try:
        service.score_unranked(conn, db.get_resume(conn, resume_id))
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_REMATCHES.discard(resume_id)
        db.set_rematch_running(conn, resume_id, False)
        if isinstance(conn, jobstore.Database):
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
            args=(resume_id, current_app.config["DATABASE"]),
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
    details, error = _details_from_form()
    if not name.strip() or not content.strip():
        error = "Resume name and content cannot be blank or whitespace only."
    if error:
        return render_template(
            "resume_edit.html",
            resume=resume,
            name=name,
            content=content,
            form=request.form,
            error=error,
        )
    db.update_resume(conn, resume_id, name, content, request.form.get("person_name"))
    db.set_resume_details(conn, resume_id, **details)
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
    if state in ("stale", "expired"):
        abort(409)
    status = request.form["status"]
    following = None
    if request.form.get("then") == "next":
        # Looked up before the change: afterwards this match has left the list.
        resume = db.get_resume(conn, match["resume_id"])
        ids = [r["match_id"] for r in service.shortlist(conn, resume)]
        if match_id in ids:
            rest = ids[ids.index(match_id) + 1:] or ids[:ids.index(match_id)]
            following = rest[0] if rest else None
    try:
        db.update_match_status(conn, match_id, status)
    except ValueError:
        abort(400)
    if following is not None:
        return redirect(url_for("main.job_detail", match_id=following))
    if request.form.get("then") == "next":
        return redirect(url_for("main.shortlist_page", resume_id=match["resume_id"]))
    if request.form.get("then") == "overview":
        return redirect(url_for("main.overview_page"))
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
    resume = db.get_resume(conn, match["resume_id"])
    judged = service.verdict_is_current(match, service.resume_hash(resume))

    return render_template(
        "job_detail.html",
        title=match["title"],
        site=match["site"],
        location=match["location"],
        workplace=match["workplace"],
        source=source_url,
        description_html=description_html,
        match_id=match_id,
        resume_id=match["resume_id"],
        score=match["score"],
        status=match["status"],
        tipped_at=match["tipped_at"],
        verdict=match["verdict"] if judged else None,
        verdict_reason=match["verdict_reason"] if judged else None,
        verdict_model=match["verdict_model"] if judged else None,
        unmet=json.loads(match["unmet"] or "[]") if judged else [],
        stale_since=since.isoformat() if state == "stale" else None,
        expired_on=since.isoformat() if state == "expired" else None,
        expired_reason=jobs.read_expired(match["job_file"])[1] if state == "expired" else None,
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
    details, error = _details_from_form()
    if not name.strip() or not content.strip():
        error = "Resume name and content cannot be blank or whitespace only."
    if error:
        return render_template(
            "resume_new.html",
            name=name,
            content=content,
            form=request.form,
            error=error,
        )
    conn = get_db()
    resume_id = db.create_resume(conn, current_app.config["RESUMES_DIR"], name, content,
                                 request.form.get("person_name"))
    db.set_resume_details(conn, resume_id, **details)
    return redirect(url_for("main.resume_detail", resume_id=resume_id))
