from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import auth, datasources, practice, query

app = FastAPI(title="SQLSense API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # In production, restrict this
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(datasources.router)
app.include_router(practice.router)
app.include_router(query.router)

@app.get("/health")
async def health_check():
    return {"status": "ok"}
