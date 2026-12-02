import inspect
from dataclasses import dataclass
from typing import Any, Callable, Protocol

import anyio

from src.mybootstrap_core_itskovichanton.alerts import AlertService, Alert
from src.mybootstrap_core_itskovichanton.utils import trim_string
from src.mybootstrap_ioc_itskovichanton.ioc import bean
from src.mybootstrap_mvc_itskovichanton.error_provider import Err, ErrorProvider


@dataclass
class Call:
    request: Any
    ip: str = None
    user_agent: str = None
    port: int = None


@dataclass
class Result:
    result: Any = None
    error: Err = None


class Action:
    def run(self, args: Any = None) -> Any:
        """Run action"""


@dataclass
class CallableAction(Action):
    call: Callable[[Any], Any]
    unbox_call: bool = False

    def run(self, args: Any = None) -> Any:
        if self.unbox_call:
            return self.call(**args)
        return self.call(args)


@dataclass
class AsyncAction(Action):
    """
    Асинхронная обёртка для синхронных экшенов,
    чтобы они не блокировали event loop в ActionRunner.
    """

    action: Callable[[Any], Any] | Action

    async def run(self, args: Any = None) -> Any:
        call = self.action.run if isinstance(self.action, Action) else self.action

        if inspect.iscoroutinefunction(call):
            r = await call(args)
        else:
            r = await anyio.to_thread.run_sync(call, args)

        if inspect.isawaitable(r):
            r = await r

        return r

    def __str__(self):
        return str(self.action)


class ActionRunner(Protocol):

    async def run(self, *actions: Action | Callable[[Any], Any], call: Any = None, unbox_call: bool = False,
                  error_provider: ErrorProvider = None) -> Result:
        ...


@bean
class ActionRunnerImpl(ActionRunner):
    default_error_provider: ErrorProvider
    alert_service: AlertService

    async def run(self,
                  *actions: Action | Callable[[Any], Any],
                  call: Any = None,
                  unbox_call: bool = False,
                  error_provider: ErrorProvider = None) -> Result:

        r = Result()
        r.result = call
        for action in actions:
            is_coroutine = False
            if callable(action) and not isinstance(action, Action):
                is_coroutine = inspect.iscoroutinefunction(action)
                action = CallableAction(call=action, unbox_call=unbox_call)
            try:
                if inspect.iscoroutinefunction(action.run) or is_coroutine:
                    r.result = await action.run(r.result)
                else:
                    r.result = action.run(r.result)
            except BaseException as e:
                action_chain = " -> ".join([trim_string(str(s), limit=50) for s in actions])
                self.alert_service.handle(e, alert=Alert(subject=f"[actions:{action_chain}]"))
                if error_provider is None:
                    error_provider = self.default_error_provider
                r.error = error_provider.provide_error(e)
                r.result = None
                break

        return r
