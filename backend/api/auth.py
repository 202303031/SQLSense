from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import text
import bcrypt
from datetime import datetime, timedelta, timezone
import jwt
import uuid

from ..core.config import get_settings
from ..db.database import get_db
from ..db.models import User
from .deps import ALGORITHM, get_current_user
from .schemas import AuthResponse, RegisterRequest, LoginRequest, User as UserSchema

router = APIRouter(prefix="/api/auth", tags=["auth"])



def hash_password(password: str) -> str:
    """Hash a password with bcrypt, truncating to bcrypt's 72-byte limit."""
    return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    return bcrypt.checkpw(password.encode("utf-8")[:72], hashed_password.encode("utf-8"))

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(days=get_settings().jwt_ttl_days)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, get_settings().jwt_secret, algorithm=ALGORITHM)

@router.post("/register", response_model=AuthResponse)
async def register(req: RegisterRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == req.email))
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Email already registered")
        
    user_id = str(uuid.uuid4())
    schema_name = f"u_{user_id.replace('-', '')}"
    hashed_pwd = hash_password(req.password)
    
    # Initialize Postgres schema and isolated read-only role for this user
    role_name = f"{schema_name}_ro"
    
    # Run the Postgres DDL to setup strict per-user data isolation
    await db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema_name}"))
    
    # Check if role exists (though it shouldn't if UUID is unique)
    role_exists = await db.execute(text(f"SELECT 1 FROM pg_roles WHERE rolname='{role_name}'"))
    if not role_exists.scalar():
        await db.execute(text(f"CREATE ROLE {role_name} NOLOGIN"))
        
    await db.execute(text(f"GRANT USAGE ON SCHEMA {schema_name} TO {role_name}"))
    await db.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema_name} TO {role_name}"))
    await db.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema_name} GRANT SELECT ON TABLES TO {role_name}"))
    
    new_user = User(
        id=user_id,
        email=req.email,
        hashed_password=hashed_pwd,
        schema_name=schema_name
    )
    
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)
    
    token = create_access_token({"sub": new_user.id})
    return AuthResponse(
        access_token=token,
        user=UserSchema(id=new_user.id, email=new_user.email)
    )

@router.post("/login", response_model=AuthResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == req.email))
    user = result.scalars().first()
    
    if not user or not verify_password(req.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
        
    token = create_access_token({"sub": user.id})
    return AuthResponse(
        access_token=token,
        user=UserSchema(id=user.id, email=user.email)
    )


@router.get("/me")
async def me(current_user: User = Depends(get_current_user)):
    return {"user": UserSchema(id=current_user.id, email=current_user.email)}
