from fastapi import FastAPI, APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import asyncio
import os
import logging
from urllib.parse import urlparse
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional
import uuid
from datetime import datetime, timezone


try:  # run as package (Docker: uvicorn backend.server:app) or from backend/ directly
    from . import aeo, auditor, full_audit, integrations
except ImportError:
    import aeo
    import auditor
    import full_audit
    import integrations

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")


# Define Models
class StatusCheck(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    client_name: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class StatusCheckCreate(BaseModel):
    client_name: str


# Contact Form Model
class ContactFormCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(None, max_length=20)
    company: Optional[str] = Field(None, max_length=100)
    message: str = Field(..., min_length=10, max_length=2000)

class ContactFormResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str
    name: str
    email: str
    phone: Optional[str]
    company: Optional[str]
    message: str
    created_at: str
    status: str


# Training Enrollment Model
class TrainingEnrollmentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(None, max_length=20)
    course: str = Field(..., min_length=1)
    experience_level: Optional[str] = Field(None)
    message: Optional[str] = Field(None, max_length=1000)

class TrainingEnrollmentResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str
    name: str
    email: str
    phone: Optional[str]
    course: str
    experience_level: Optional[str]
    message: Optional[str]
    created_at: str
    status: str


# Routes
@api_router.get("/")
async def root():
    return {"message": "BikerTechie API is running"}

@api_router.post("/status", response_model=StatusCheck)
async def create_status_check(input: StatusCheckCreate):
    status_dict = input.model_dump()
    status_obj = StatusCheck(**status_dict)
    
    doc = status_obj.model_dump()
    doc['timestamp'] = doc['timestamp'].isoformat()
    
    _ = await db.status_checks.insert_one(doc)
    return status_obj

@api_router.get("/status", response_model=List[StatusCheck])
async def get_status_checks():
    status_checks = await db.status_checks.find({}, {"_id": 0}).to_list(1000)
    
    for check in status_checks:
        if isinstance(check['timestamp'], str):
            check['timestamp'] = datetime.fromisoformat(check['timestamp'])
    
    return status_checks


# Contact Form Endpoint
@api_router.post("/contact", response_model=ContactFormResponse)
async def submit_contact_form(form_data: ContactFormCreate):
    try:
        contact_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        
        doc = {
            "id": contact_id,
            "name": form_data.name,
            "email": form_data.email,
            "phone": form_data.phone,
            "company": form_data.company,
            "message": form_data.message,
            "created_at": created_at,
            "status": "new"
        }
        
        await db.contact_submissions.insert_one(doc)
        
        # Return without _id
        return ContactFormResponse(
            id=contact_id,
            name=form_data.name,
            email=form_data.email,
            phone=form_data.phone,
            company=form_data.company,
            message=form_data.message,
            created_at=created_at,
            status="new"
        )
    except Exception as e:
        logging.error(f"Error submitting contact form: {e}")
        raise HTTPException(status_code=500, detail="Failed to submit contact form")


@api_router.get("/contact", response_model=List[ContactFormResponse])
async def get_contact_submissions():
    submissions = await db.contact_submissions.find({}, {"_id": 0}).to_list(1000)
    return submissions


# Training Enrollment Endpoint
@api_router.post("/training/enroll", response_model=TrainingEnrollmentResponse)
async def submit_training_enrollment(enrollment: TrainingEnrollmentCreate):
    try:
        enrollment_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        
        doc = {
            "id": enrollment_id,
            "name": enrollment.name,
            "email": enrollment.email,
            "phone": enrollment.phone,
            "course": enrollment.course,
            "experience_level": enrollment.experience_level,
            "message": enrollment.message,
            "created_at": created_at,
            "status": "pending"
        }
        
        await db.training_enrollments.insert_one(doc)
        
        return TrainingEnrollmentResponse(
            id=enrollment_id,
            name=enrollment.name,
            email=enrollment.email,
            phone=enrollment.phone,
            course=enrollment.course,
            experience_level=enrollment.experience_level,
            message=enrollment.message,
            created_at=created_at,
            status="pending"
        )
    except Exception as e:
        logging.error(f"Error submitting training enrollment: {e}")
        raise HTTPException(status_code=500, detail="Failed to submit enrollment")


@api_router.get("/training/enrollments", response_model=List[TrainingEnrollmentResponse])
async def get_training_enrollments():
    enrollments = await db.training_enrollments.find({}, {"_id": 0}).to_list(1000)
    return enrollments


# Audit Models
class AuditRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    competitor: Optional[str] = Field(None, max_length=2048)
    location: Optional[int] = None

# Portal Models
class TicketItem(BaseModel):
    id: str
    subject: str
    status: str
    category: str
    created_at: str

class PortalStatusResponse(BaseModel):
    project_name: str
    progress_percentage: int
    current_phase: str
    uptime_percentage: float
    api_latency_ms: int
    active_tickets: List[TicketItem]

# Audit Endpoint — a real, live audit (see auditor.py). Nothing is simulated.
def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@api_router.post("/audit")
async def perform_audit(payload: AuditRequest, request: Request):
    if not auditor.rate_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="You've run a lot of audits in a short time. Please wait a few minutes and try again.")

    competitor = (payload.competitor or "").strip()
    try:
        primary_url = auditor.normalize_url(payload.url)
        competitor_url = auditor.normalize_url(competitor) if competitor else None
    except auditor.AuditError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    if competitor_url and urlparse(competitor_url).hostname == urlparse(primary_url).hostname:
        raise HTTPException(status_code=400, detail="Enter a different domain to compare against.")

    location = payload.location if payload.location in integrations.LOCATIONS else integrations.DEFAULT_LOCATION

    def extra(result, name):
        if isinstance(result, Exception):
            logger.exception("%s failed", name, exc_info=result)
            return {"status": "error", "message": f"{name} data couldn't be loaded."}
        return result

    async def analyze(u, allow_partial=False):
        """Audit one site. PageSpeed (free, slowest) starts at once; paid search data starts
        only after the site has actually loaded, so a dead or timed-out site costs nothing."""
        psi_task = asyncio.ensure_future(asyncio.to_thread(integrations.pagespeed, u))
        # The multi-page crawl (free, ~10 s) runs alongside the single-page audit.
        crawl_task = asyncio.ensure_future(asyncio.to_thread(full_audit.cached_crawl, u))
        try:
            report = await asyncio.to_thread(auditor.cached_audit, u)
        except auditor.SiteBlocked as exc:
            # The site refused our crawler. Google's PageSpeed and search data don't need
            # our fetch, so the main site still gets a partial report.
            if not allow_partial:
                psi_task.cancel()
                return None, exc
            report = auditor.blocked_report(exc)
        except auditor.AuditError as exc:
            psi_task.cancel()
            return None, exc
        except Exception as exc:
            psi_task.cancel()
            logger.exception("Audit of %s failed", u, exc_info=exc)
            return None, auditor.AuditError(f"Something went wrong while analyzing {urlparse(u).hostname}.", 500)
        async def search_then_prompts():
            sd = await asyncio.to_thread(integrations.search_data, report["domain"], location)
            prompts = None
            if sd.get("status") != "not_configured":
                topic = aeo.auto_topic(report, sd)
                if topic:
                    prompts = await asyncio.to_thread(integrations.ai_prompts, topic, report["domain"], location, None)
            return sd, prompts

        both, psi = await asyncio.gather(search_then_prompts(), psi_task, return_exceptions=True)
        search, prompts = both if not isinstance(both, Exception) else (extra(both, "Search"), None)
        full = auditor.rescore(report, aeo.visibility_checks(search, prompts, auditor._check))
        full = full_audit.merge(full, await crawl_task)
        return {**full, "pagespeed": extra(psi, "PageSpeed"), "search": search, "ai_prompts": prompts,
                "competitors": aeo.competitor_summary(report["domain"], search, prompts)}, None

    targets = [primary_url] + ([competitor_url] if competitor_url else [])
    outcomes = await asyncio.gather(*(analyze(u, allow_partial=(u == primary_url)) for u in targets))

    primary, primary_err = outcomes[0]
    if primary_err:
        raise HTTPException(status_code=primary_err.status_code, detail=primary_err.message)

    response = {"primary": primary, "competitor": None, "competitor_error": None, "comparison": None,
                "location": location}
    if competitor_url:
        comp, comp_err = outcomes[1]
        if primary.get("blocked"):
            response["competitor_error"] = (f"{primary['domain']} blocks automated checks, so a side-by-side "
                                            "comparison isn't possible. Its partial report is shown instead.")
        elif comp_err:
            response["competitor_error"] = comp_err.message
        else:
            gap = await asyncio.to_thread(integrations.keyword_gap, primary["domain"], comp["domain"], location)
            response["competitor"] = comp
            response["comparison"] = {**auditor.compare_reports(primary, comp), "keyword_gap": extra(gap, "Keyword gap")}
    return response


class AiPromptsRequest(BaseModel):
    topic: str = Field(..., min_length=1, max_length=80)
    domain: Optional[str] = Field(None, max_length=253)
    location: Optional[int] = None
    platform: Optional[str] = Field(None, max_length=20)


@api_router.post("/ai-prompts")
async def ai_prompts(payload: AiPromptsRequest, request: Request):
    """What people ask AI tools about a topic (paid lookup, run on demand)."""
    if not auditor.rate_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="You've run a lot of searches in a short time. Please wait a few minutes and try again.")
    result = await asyncio.to_thread(integrations.ai_prompts, payload.topic, payload.domain,
                                     payload.location or integrations.DEFAULT_LOCATION, payload.platform)
    if result["status"] == "invalid":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@api_router.get("/audit/config")
async def audit_config():
    """Which optional data sources are switched on (no secrets, no spend figures)."""
    st = integrations.status()
    return {"pagespeed": st["pagespeed"], "search_data": st["dataforseo"], "locations": st["locations"],
            "default_location": integrations.DEFAULT_LOCATION}

# Portal Endpoint
@api_router.get("/portal/status", response_model=PortalStatusResponse)
async def get_portal_status():
    return PortalStatusResponse(
        project_name="BikerTechie Enterprise AI Pipeline",
        progress_percentage=68,
        current_phase="API Integration & Core Testing",
        uptime_percentage=99.98,
        api_latency_ms=42,
        active_tickets=[
            TicketItem(id="TKT-1082", subject="Configure CORS headers for staging environments", status="In Progress", category="DevOps", created_at="2026-07-10T14:22:00Z"),
            TicketItem(id="TKT-1085", subject="GCP Pub/Sub worker node scaling bottleneck", status="Open", category="Infrastructure", created_at="2026-07-11T09:15:00Z"),
            TicketItem(id="TKT-1076", subject="Database index optimization for metrics query", status="Resolved", category="Database", created_at="2026-07-08T11:45:00Z")
        ]
    )


# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()


# Serve static files from the React frontend build directory if it exists
frontend_build_path = ROOT_DIR.parent / "frontend" / "build"
if frontend_build_path.exists():
    app.mount("/", StaticFiles(directory=str(frontend_build_path), html=True), name="frontend")

    @app.exception_handler(404)
    async def not_found_handler(request, exc):
        if request.url.path.startswith("/api"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        index_path = frontend_build_path / "index.html"
        if index_path.exists():
            return FileResponse(str(index_path))
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
