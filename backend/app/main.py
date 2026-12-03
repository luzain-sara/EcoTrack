from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings

settings = get_settings()

app = FastAPI(
    title="SmartWaste API",
    description="City-wide intelligent waste management system",
    version="1.0.0",
)

# Allow the React frontend (Vite dev server / Vercel) to call this API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def home():
    return {"message": "SmartWaste Backend Running"}


@app.get("/health")
def health():
    return {"status": "healthy"}
