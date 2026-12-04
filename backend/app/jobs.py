"""Finite API-owned tasks: no polling loop or separate worker service."""
import asyncio
import logging

from sqlalchemy import select

from .bundle_jobs import process_one as process_bundle
from .config import settings
from .db import DB, Document, Job
from .folder_sync import sync_one
from .ingestion import process_one
from .studio.jobs import process_one as process_studio
from .v5_registration import auto_register


def recover_jobs():
    with DB() as db:
        for job in db.scalars(select(Job).where(Job.status == "processing")):
            job.status = "queued"
            doc = db.get(Document, job.document_id)
            if doc:
                doc.status = "queued"
        db.commit()


def run_step(step):
    return asyncio.run(step())


class JobRunner:
    def __init__(self):
        self.task = None
        self.registration = None
        self.bundle_task = None
        self.bundle_requested = False
        self.closing = False
        self.studio_task = None
        self.studio_requested = False
        self.requested = False

    async def start(self):
        if settings.v5_auto_register and settings.bundle_path and settings.qdrant_manifest:
            self.registration = asyncio.create_task(asyncio.to_thread(auto_register))
        if settings.on_demand_jobs:
            await asyncio.to_thread(recover_jobs)
            self.request()
            self.request_studio()
        self.request_bundle()

    def request_bundle(self):
        self.bundle_requested = True
        if self.bundle_task is None or self.bundle_task.done():
            self.bundle_task = asyncio.create_task(self.drain_bundles())

    async def drain_bundles(self):
        try:
            if self.registration is not None:
                await self.registration
            while self.bundle_requested:
                self.bundle_requested = False
                if await asyncio.to_thread(process_bundle) and not self.closing:
                    self.request()
        except Exception:
            logging.exception("On-demand bundle import failed")

    def request_studio(self):
        if not settings.on_demand_jobs or not settings.studio_enabled:
            return
        self.studio_requested = True
        if self.studio_task is None or self.studio_task.done():
            self.studio_task = asyncio.create_task(self.drain_studio())

    async def drain_studio(self):
        try:
            while self.studio_requested:
                self.studio_requested = False
                while await process_studio():
                    pass
        except Exception:
            logging.exception("On-demand Studio processing failed")

    def request(self):
        if not settings.on_demand_jobs:
            return
        self.requested = True
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.drain())

    async def drain(self):
        try:
            while self.requested:
                self.requested = False
                seen = set()
                async def scan():
                    return await sync_one(seen=seen)
                while await asyncio.to_thread(run_step, scan):
                    pass
                while await asyncio.to_thread(run_step, process_one):
                    pass
        except Exception:
            logging.exception("On-demand Atlas processing failed")

    async def close(self):
        self.closing = True
        if self.studio_task:
            self.studio_task.cancel()
        if self.bundle_task is not None:
            await self.bundle_task
        tasks = [task for task in (self.task, self.registration, self.studio_task) if task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
