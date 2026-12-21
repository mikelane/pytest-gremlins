"""The FastAPI application."""

from fastapi import FastAPI
from myapi.routers import users

app = FastAPI(title='myapi')
app.include_router(users.router)
