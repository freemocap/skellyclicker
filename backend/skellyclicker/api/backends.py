"""Model backends and their worker environments (03 §Backends, 06 §Environment management).

Installing, repairing, adopting an existing environment and re-checking run as user-scoped
jobs (kind ``env_install``): they don't need a project and keep running when one closes.
Each publishes ``backends.changed`` when it starts and ends, so the list refreshes.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.state import AppState
from skellyclicker.backends.envs import EnvCancelled, EnvStatus
from skellyclicker.jobs.runner import Job, JobCancelled, JobContext

router = APIRouter(tags=["backends"])


class InstallEnvRequest(BaseModel):
    repair: bool = False  # rebuild even if an env for this app version exists


class UseExistingEnvRequest(BaseModel):
    python: str  # an interpreter, or an environment folder (conda env, venv)


class EnvJobStarted(BaseModel):
    job: Job
    status: EnvStatus


@router.get("/backends", response_model=list[EnvStatus])
def list_backends(state: StateDep):
    """Each backend's worker environment: state, framework version, device, last check."""
    return state.envs.statuses()


@router.get("/backends/{name}", response_model=EnvStatus)
def get_backend_env(name: str, state: StateDep):
    return state.envs.status(name)


def _start(
    state: AppState, name: str, what: str, work: Callable[[JobContext], EnvStatus]
) -> EnvJobStarted:
    envs = state.envs
    envs.spec(name)  # 404 for an unknown backend before anything starts

    def run(ctx: JobContext) -> dict:
        try:
            status = work(ctx)
        except EnvCancelled:
            raise JobCancelled() from None
        finally:
            envs.release(name)
            state.bus.publish("backends.changed", ["backends"], {"name": name})
        return {"state": status.state, "framework_version": status.framework_version}

    envs.reserve(name, "")  # 409 now if this env is already being worked on
    try:
        job = state.jobs.submit(
            "env_install",
            run,
            params={"backend": name, "action": what},
            scope="user",
            message=f"{what} {name}",
        )
    except BaseException:
        envs.release(name)
        raise
    envs.note_job(name, job.job_id)
    state.bus.publish("backends.changed", ["backends"], {"name": name})
    return EnvJobStarted(job=job, status=envs.status(name))


@router.post("/backends/{name}/install", response_model=EnvJobStarted, status_code=202)
def install_backend_env(name: str, body: InstallEnvRequest, state: StateDep):
    """Build the managed environment from the lockfile (``repair``: rebuild it), then check it."""

    def work(ctx: JobContext) -> EnvStatus:
        return state.envs.install(
            name,
            repair=body.repair,
            progress=ctx.progress,
            log_line=ctx.log,
            cancel_check=lambda: ctx.cancel_event.is_set(),
            reserved=True,
        )

    return _start(state, name, "repair" if body.repair else "install", work)


@router.post("/backends/{name}/use-existing", response_model=EnvJobStarted, status_code=202)
def use_existing_backend_env(name: str, body: UseExistingEnvRequest, state: StateDep):
    """Use an environment the user already has. Only SkellyClicker's worker packages are
    installed into it (its framework, torch and numpy are left as they are)."""

    def work(ctx: JobContext) -> EnvStatus:
        return state.envs.use_existing(
            name,
            body.python,
            progress=ctx.progress,
            log_line=ctx.log,
            cancel_check=lambda: ctx.cancel_event.is_set(),
            reserved=True,
        )

    return _start(state, name, "use-existing", work)


@router.post("/backends/{name}/check", response_model=EnvJobStarted, status_code=202)
def check_backend_env(name: str, state: StateDep):
    """Run the environment's check again (after a driver or CUDA change, say)."""

    def work(ctx: JobContext) -> EnvStatus:
        return state.envs.check(name, progress=ctx.progress, log_line=ctx.log)

    return _start(state, name, "check", work)


@router.delete("/backends/{name}/env", response_model=EnvStatus)
def remove_backend_env(name: str, state: StateDep):
    """Delete the managed environment, or forget an existing one (which is left untouched)."""
    status = state.envs.remove(name)
    state.bus.publish("backends.changed", ["backends"], {"name": name})
    return status
