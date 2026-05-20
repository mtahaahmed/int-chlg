import csv
import io
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.database import Database
from app.s3 import APP_ENV, S3Client, S3NotConfiguredError

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(name)s  %(message)s")
logger = logging.getLogger(__name__)

db = Database()
s3 = S3Client()


@asynccontextmanager
async def lifespan(app: FastAPI):
    s3.configure_glacier_lifecycle()
    yield


app = FastAPI(title="CSV Processor", lifespan=lifespan)
templates = Jinja2Templates(directory="app/templates")


def _base_ctx(request: Request) -> dict:
    return {
        "request": request,
        "files": db.get_files(),
        "s3_configured": s3.enabled,
        "app_env": APP_ENV,
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", _base_ctx(request))


@app.post("/upload", response_class=HTMLResponse)
async def upload_csv(request: Request, file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".csv"):
        return templates.TemplateResponse(
            "index.html",
            {**_base_ctx(request), "error": "Only .csv files are accepted."},
            status_code=400,
        )

    content = await file.read()
    text = content.decode("utf-8-sig")

    # Detect delimiter
    sample = text[:2048]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","

    # Detect header row
    first_line = text.splitlines()[0] if text.strip() else ""
    has_header = not all(
        part.strip('"').replace(".", "").isdigit()
        for part in first_line.split(delimiter)
        if part.strip()
    )

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = list(reader)

    if has_header and all_rows:
        headers = all_rows[0]
        rows = [dict(zip(headers, r)) for r in all_rows[1:]]
    else:
        col_count = max((len(r) for r in all_rows), default=0)
        headers = [f"Col {i + 1}" for i in range(col_count)]
        rows = [dict(zip(headers, r)) for r in all_rows]

    # S3 upload — non-fatal: CSV is always shown regardless of outcome
    s3_warning = None
    try:
        s3_key = s3.upload(content, file.filename)
        db.save_file(file.filename, s3_key, len(rows))
        logger.info("Processed %s: %d rows", file.filename, len(rows))
    except S3NotConfiguredError:
        s3_warning = "S3 is not configured — file was not archived. Set S3_BUCKET_NAME to enable cloud storage."
        logger.warning("S3 upload skipped for %s: not configured", file.filename)
    except Exception as e:
        s3_warning = f"S3 upload failed — file was not archived. Reason: {e}"
        logger.error("S3 upload failed for %s: %s", file.filename, e)

    return templates.TemplateResponse(
        "index.html",
        {
            **_base_ctx(request),
            "result": {
                "filename": file.filename,
                "headers": headers,
                "rows": rows,
                "s3_warning": s3_warning,
            },
        },
    )
