"""Round report (tasks 12.2 and 12.3), all routes need the function key (?code=...).

GET  /api/report[?run=<name>][&format=html|json|signed|pdf]
     html and json as before; signed = the JSON report in an Ed25519-signed envelope
     (report_sign.py); pdf = a printable copy.
POST /api/round-complete?run=<name>
     The round-completed webhook: builds the run's report, signs it and stores
     reports/<run>/report.json (the signed envelope, which also carries the PDF's SHA-256) and
     reports/<run>/report.pdf in Blob storage, using REPORT_SAS_URL (a SAS for the reports
     container with create and write only).
App settings: BLOB_SAS_URL (read and list on the runs container), REPORT_SIGNING_KEY (hex seed),
REPORT_SAS_URL. Error replies never include exception text, which could carry a SAS URL.
"""
import hashlib
import json
import logging
import os
import re
import urllib.parse
import urllib.request

import azure.functions as func

from fedfleet_report import build_report, render_html, split_sas
from report_pdf import render_pdf
from report_sign import key_id, private_key, public_hex, sign

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
RUN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")   # no "..", no leading "/"


def _signed(data: dict) -> tuple[dict, bytes, str]:
    seed = os.environ.get("REPORT_SIGNING_KEY", "")
    if not seed:
        raise LookupError("REPORT_SIGNING_KEY is not set")
    kid = key_id(public_hex(private_key(seed)))
    pdf = render_pdf(data, kid)
    envelope = sign({**data, "pdf_sha256": hashlib.sha256(pdf).hexdigest()}, seed)
    return envelope, pdf, kid


def _put_blob(sas_url: str, name: str, body: bytes, content_type: str) -> None:
    base, sas = split_sas(sas_url)
    req = urllib.request.Request(f"{base}/{urllib.parse.quote(name, safe='/')}?{sas}", data=body, method="PUT",
                                 headers={"x-ms-blob-type": "BlockBlob", "Content-Type": content_type,
                                          "x-ms-version": "2021-08-06"})
    with urllib.request.urlopen(req, timeout=20) as r:
        if r.status not in (200, 201):
            raise OSError(f"blob PUT {r.status}")


def _fail(e: Exception, what: str) -> func.HttpResponse:
    logging.error("%s failed: %s", what, type(e).__name__)
    return func.HttpResponse(f"{what} failed: {type(e).__name__}", status_code=502)


@app.route(route="report", methods=["GET"])
def report(req: func.HttpRequest) -> func.HttpResponse:
    sas = os.environ.get("BLOB_SAS_URL", "")
    if not sas:
        return func.HttpResponse("BLOB_SAS_URL is not set", status_code=500)
    fmt = req.params.get("format", "html")
    if fmt not in ("html", "json", "signed", "pdf"):
        return func.HttpResponse("format: html, json, signed or pdf", status_code=400)
    try:
        data = build_report(sas, run=req.params.get("run"))
        if fmt in ("signed", "pdf"):
            envelope, pdf, _ = _signed(data)
    except (ValueError, LookupError) as e:
        return func.HttpResponse(str(e), status_code=500)
    except Exception as e:                        # never echo the exception text: it may carry the SAS URL
        return _fail(e, "report")
    if fmt == "json":
        return func.HttpResponse(json.dumps(data, indent=2), mimetype="application/json")
    if fmt == "signed":
        return func.HttpResponse(json.dumps(envelope, indent=2), mimetype="application/json")
    if fmt == "pdf":
        return func.HttpResponse(pdf, mimetype="application/pdf",
                                 headers={"Content-Disposition": "inline; filename=fedfleet-report.pdf"})
    return func.HttpResponse(render_html(data), mimetype="text/html")


@app.route(route="round-complete", methods=["POST"])
def round_complete(req: func.HttpRequest) -> func.HttpResponse:
    run = req.params.get("run", "")
    if len(run) > 200 or not RUN_RE.match(run):
        return func.HttpResponse("run: a run folder name", status_code=400)
    sas, out = os.environ.get("BLOB_SAS_URL", ""), os.environ.get("REPORT_SAS_URL", "")
    if not sas or not out:
        return func.HttpResponse("BLOB_SAS_URL or REPORT_SAS_URL is not set", status_code=500)
    try:
        data = build_report(sas, run=run)
        if not data["runs"]:
            return func.HttpResponse(f"no run named {run}", status_code=404)
        envelope, pdf, kid = _signed(data)
        _put_blob(out, f"{run}/report.json", json.dumps(envelope, indent=1).encode(), "application/json")
        _put_blob(out, f"{run}/report.pdf", pdf, "application/pdf")
    except (ValueError, LookupError) as e:
        return func.HttpResponse(str(e), status_code=500)
    except Exception as e:
        return _fail(e, "round-complete")
    r = data["runs"][0]
    return func.HttpResponse(json.dumps({"run": run, "rounds": r.get("rounds"), "key_id": kid,
                                         "stored": [f"{run}/report.json", f"{run}/report.pdf"]}),
                             mimetype="application/json")
