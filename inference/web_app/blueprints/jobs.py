# -*- coding: utf-8 -*-
"""
Jobs Blueprint - Persistent Job Queue polling & status checks.
Never returns early 404 for existing jobs.
"""
from flask import Blueprint, jsonify
from src.jobs.queue import PersistentJobQueue

jobs_bp = Blueprint("jobs_bp", __name__)

@jobs_bp.route("/api/v1/jobs/<job_id>", methods=["GET"])
def get_job(job_id):
    queue = PersistentJobQueue()
    job = queue.get_job(job_id)
    if not job:
        return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": "Không tìm thấy job."}}), 404
        
    return jsonify({
        "success": True,
        "data": {
            "job_id": job["id"],
            "status": job["status"],
            "progress": job["progress"],
            "stage": job["stage"],
            "attempts": job["attempts"],
            "error_message": job["error_message"],
            "document_id": job["document_id"],
            "filename": job.get("filename"),
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "completed_at": job["completed_at"]
        },
        "error": None
    })
