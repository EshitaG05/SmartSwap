import hmac
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, EmailStr, Field

from auth import (
    clear_session_cookie,
    create_user,
    get_current_user_optional,
    get_user_by_email,
    hash_password,
    init_auth_db,
    list_all_feedback,
    list_all_users,
    require_authenticated_user,
    save_feedback,
    set_session_cookie,
    verify_password,
)
from engine import SmartSwapEngine

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="SmartSwap Decision Engine", version="2.4.0")

allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "*")
allowed_origins = [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

init_auth_db()
engine = SmartSwapEngine(data_path=str(BASE_DIR / "saas_tools.csv"))


class SignupRequest(BaseModel):
    email: EmailStr
    organization: str = Field(..., min_length=2, max_length=100)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class RecommendRequest(BaseModel):
    current_tool: str = Field(..., min_length=1, max_length=100)
    team_size: int = Field(default=10, ge=1, le=10000)
    max_budget_monthly: float = Field(default=50.0, ge=0.0, le=1_000_000.0)
    must_have_features: List[str] = Field(default_factory=list)
    natural_query: Optional[str] = Field(default="", max_length=500)


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "tools_loaded": len(engine.df),
        "auth_backend": "mongodb",
    }


@app.get("/")
def serve_login(request: Request):
    if get_current_user_optional(request):
        return RedirectResponse(url="/dashboard", status_code=302)
    login_path = BASE_DIR / "login.html"
    if login_path.exists():
        return FileResponse(login_path)
    raise HTTPException(status_code=404, detail="login.html not found")


@app.get("/dashboard")
def serve_dashboard(request: Request):
    if not get_current_user_optional(request):
        return RedirectResponse(url="/", status_code=302)
    index_path = BASE_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    raise HTTPException(status_code=404, detail="index.html not found")


@app.post("/auth/signup")
def signup(req: SignupRequest, response: Response):
    email = req.email.strip().lower()
    org = req.organization.strip()

    if get_user_by_email(email):
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists. Please sign in.",
        )

    pwd_hash = hash_password(req.password)
    create_user(email=email, organization=org, password_hash=pwd_hash)
    set_session_cookie(response, email=email, organization=org)
    return {"status": "authenticated", "email": email, "organization": org}


@app.post("/auth/login")
def login(req: LoginRequest, response: Response):
    email = req.email.strip().lower()
    user = get_user_by_email(email)

    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    set_session_cookie(response, email=user["email"], organization=user["organization"])
    return {
        "status": "authenticated",
        "email": user["email"],
        "organization": user["organization"],
    }


@app.post("/auth/logout")
def logout(response: Response):
    clear_session_cookie(response)
    return {"status": "logged_out"}


@app.get("/auth/me")
def get_me(user: dict = Depends(require_authenticated_user)):
    return {"email": user["email"], "organization": user["org"]}


@app.get("/admin/users")
def get_registered_users(x_admin_secret: str = Header(default="")):
    """Protected endpoint to view all signed-up organizations and emails."""
    expected = os.getenv("ADMIN_SECRET", "").strip()
    if not expected or not hmac.compare_digest(x_admin_secret, expected):
        raise HTTPException(status_code=403, detail="Invalid or missing X-Admin-Secret header.")

    users = list_all_users()
    for u in users:
        u["signed_up_at"] = datetime.fromtimestamp(u["created_at"], tz=timezone.utc).isoformat()
    return {"total_users": len(users), "users": users}

class FeedbackRequest(BaseModel):
    email: Optional[str] = Field(default="anonymous", max_length=120)
    organization: Optional[str] = Field(default="Unknown", max_length=120)
    rating: int = Field(default=5, ge=1, le=5)
    category: str = Field(default="General", max_length=50)
    message: str = Field(default="", max_length=1000)


@app.post("/feedback")
def submit_feedback(req: FeedbackRequest):
    save_feedback(
        email=(req.email or "anonymous").strip(),
        organization=(req.organization or "Unknown").strip(),
        rating=req.rating,
        category=req.category.strip(),
        message=req.message.strip(),
    )
    return {"status": "received"}


@app.get("/admin/feedback")
def get_all_feedback(x_admin_secret: str = Header(default="")):
    expected = os.getenv("ADMIN_SECRET", "").strip()
    if not expected or not hmac.compare_digest(x_admin_secret, expected):
        raise HTTPException(status_code=403, detail="Invalid or missing X-Admin-Secret header.")

    items = list_all_feedback()
    for item in items:
        item["submitted_at"] = datetime.fromtimestamp(item["created_at"], tz=timezone.utc).isoformat()
    return {"total_feedback": len(items), "feedback": items}


@app.get("/tools")
def get_tools(user: dict = Depends(require_authenticated_user)):
    tools = engine.df[["tool_name", "category", "license_type"]].to_dict(orient="records")
    return {"tools": tools}


@app.get("/features")
def get_features(user: dict = Depends(require_authenticated_user)):
    features = [
        {
            "id": col,
            "label": col.replace("has_", "").replace("is_", "").replace("_", " ").title(),
        }
        for col in engine.feature_cols
    ]
    return {"features": features}


@app.post("/recommend")
def get_recommendations(req: RecommendRequest, user: dict = Depends(require_authenticated_user)):
    result = engine.recommend(
        current_tool_name=req.current_tool,
        team_size=req.team_size,
        max_budget_monthly=req.max_budget_monthly,
        must_have_features=req.must_have_features,
        natural_query=req.natural_query or "",
    )
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", 8000))
    is_dev = os.getenv("ENV", "development").lower() == "development"
    host = os.getenv("HOST", "127.0.0.1" if is_dev else "0.0.0.0")
    uvicorn.run("main:app", host=host, port=port, reload=is_dev)