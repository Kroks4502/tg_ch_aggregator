import asyncio

from apscheduler.schedulers.asyncio import AsyncIOScheduler

scheduler = AsyncIOScheduler()
_active_jobs: set[asyncio.Task] = set()


def add_job(job, *args, **kwargs):
    async def tracked_job(*job_args):
        task = asyncio.current_task()
        _active_jobs.add(task)
        try:
            await job(*job_args)
        finally:
            _active_jobs.discard(task)

    kwargs.setdefault("name", kwargs.get("id") or job.__name__)
    return scheduler.add_job(tracked_job, *args, **kwargs)


async def wait_for_active_jobs():
    await asyncio.gather(*_active_jobs, return_exceptions=True)
