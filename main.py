from fastapi import FastAPI, Body, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from base import things_collection, user_history_collection
from supabase_client import reset_password_email, signup_user, supabase
from pydantic import BaseModel, Field
import uuid
import os
from datetime import datetime, timezone

app = FastAPI()


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=128)


class SignupRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=128)


class SearchRequest(BaseModel):
    search_query: str = ""


class AddThingRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    type: str = Field(..., min_length=1, max_length=80)
    location: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=800)
    status: str = Field(default="active", max_length=40)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)


class UserHistoryRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=80)
    detail: str = Field(default="", max_length=500)
    status: str = Field(default="Succes", max_length=40)


def _get_origins() -> list[str]:
    configured = os.getenv(
        "FRONTEND_ORIGINS",
        "http://127.0.0.1:5501,http://localhost:5501,http://127.0.0.1:5500,http://localhost:5500,http://127.0.0.1:8000,http://localhost:8000,http://127.0.0.1:3000,http://localhost:3000,http://127.0.0.1:8080,http://localhost:8080",
    )
    origins = [origin.strip() for origin in configured.split(",") if origin.strip()]
    # Ajouter localhost et 127.0.0.1 pour tous les ports locaux en dev
    return origins


def _extract_bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    token = header.replace("Bearer ", "", 1).strip()
    return token or None


def _get_role_from_token(token: str) -> str:
    user_response = supabase.auth.get_user(token)
    user = getattr(user_response, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Token invalide")

    profile = (
        supabase.table("utilisateur")
        .select("role")
        .eq("id", user.id)
        .maybe_single()
        .execute()
    )
    if profile.data:
        return profile.data.get("role", "user")
    return "user"


def _get_user_from_token(token: str):
    user_response = supabase.auth.get_user(token)
    user = getattr(user_response, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Token invalide")

    email = getattr(user, "email", None) or ""
    role = _get_role_from_token(token)
    return {
        "id": user.id,
        "email": email,
        "role": role,
    }


def _require_auth(request: Request):
    token = _extract_bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Token manquant")
    return _get_user_from_token(token)


def _require_admin(request: Request) -> None:
    token = _extract_bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Token manquant")
    role = _get_role_from_token(token)
    if role != "admin":
        raise HTTPException(status_code=403, detail="Acces refuse: Admin requis")


app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_origins(),
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=3600,
)


@app.get("/")
def root():
    return {"message": "API is running"}


@app.post("/login")
def login(data: LoginRequest = Body(...)):
    email = data.email.strip().lower()
    password = data.password

    if "@" not in email:
        raise HTTPException(status_code=400, detail="Email invalide")

    try:
        auth_response = supabase.auth.sign_in_with_password({"email": email, "password": password})

        if not auth_response.user or not auth_response.session:
            raise HTTPException(status_code=401, detail="Identifiants invalides")

        user_id = auth_response.user.id
        user_role = "user"

        try:
            query = supabase.table("utilisateur").select("role").eq("id", user_id).maybe_single().execute()
            if query.data:
                user_role = query.data.get("role", "user")
            else:
                print(f"Profil absent pour {email}")
        except Exception as role_error:
            print(f"Erreur lecture table: {role_error}")

        return {
            "access_token": auth_response.session.access_token,
            "role": user_role,
            "email": email,
        }
    except HTTPException:
        raise
    except Exception as e:
        print(f"Erreur Login: {e}")
        raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect")


@app.post("/signup")
def signup(data: SignupRequest = Body(...)):
    email = data.email.strip().lower()
    password = data.password

    if "@" not in email:
        raise HTTPException(status_code=400, detail="Email invalide")

    try:
        res = signup_user(email, password)

        if res.user:
            user_id = res.user.id

            supabase.table("utilisateur").insert(
                {
                    "id": user_id,
                    "email": email,
                    "role": "user",
                }
            ).execute()

            return {"success": True, "message": "Compte cree et profil enregistre"}
        raise HTTPException(status_code=400, detail="Erreur lors du signup")
    except HTTPException:
        raise
    except Exception as e:
        print(f"Erreur signup: {e}")
        raise HTTPException(status_code=500, detail="Impossible de creer le compte")


@app.post("/things/search")
def search_things(data: SearchRequest = Body(...)):
    search_query = data.search_query
    query = {"name": {"$regex": search_query, "$options": "i"}}
    results = list(things_collection.find(query))
    for item in results:
        item["_id"] = str(item["_id"])
    return results


@app.get("/user/profile")
def get_user_profile(request: Request):
    user = _require_auth(request)
    return user


@app.post("/user/things/search")
def search_things_for_user(request: Request, data: SearchRequest = Body(...)):
    _require_auth(request)
    return search_things(data)


@app.get("/user/history")
def get_user_history(request: Request):
    user = _require_auth(request)
    cursor = (
        user_history_collection.find({"user_id": user["id"]}, {"_id": 0})
        .sort("created_at", -1)
        .limit(50)
    )
    entries = list(cursor)

    for entry in entries:
        entry.setdefault("date", entry.get("created_at", ""))
        entry.pop("created_at", None)

    return entries


@app.post("/user/history")
def add_user_history(request: Request, data: UserHistoryRequest = Body(...)):
    user = _require_auth(request)
    now_iso = datetime.now(timezone.utc).isoformat()
    doc = {
        "user_id": user["id"],
        "email": user["email"],
        "action": data.action,
        "detail": data.detail,
        "status": data.status,
        "date": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "created_at": now_iso,
    }
    user_history_collection.insert_one(doc)
    return {"success": True}


@app.post("/things/add")
def add_thing(request: Request, data: AddThingRequest = Body(...)):
    _require_admin(request)

    try:
        generated_id = str(uuid.uuid4())[:8]
        new_item = {
            "id": generated_id,
            "name": data.name,
            "type": data.type,
            "location": {"room": data.location},
            "description": data.description,
            "status": data.status,
        }
        things_collection.insert_one(new_item)
        return {"message": "Succes", "id": generated_id}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Erreur MongoDB")


@app.delete("/things/{thing_id}")
def delete_thing(thing_id: str, request: Request):
    _require_admin(request)

    try:
        result = things_collection.delete_one({"id": thing_id})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Objet non trouve")
        return {"success": True, "message": "Objet supprime"}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Erreur suppression")


@app.post("/auth/forgot")
def forgot_password(data: ForgotPasswordRequest = Body(...)):
    email = data.email.strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Email invalide")
    try:
        reset_url = os.getenv("RESET_PASSWORD_URL", "http://127.0.0.1:5501/reset.html")
        reset_password_email(email, reset_url)
        return {"success": True, "message": "Email envoye"}
    except Exception:
        raise HTTPException(status_code=500, detail="Erreur envoi email")
