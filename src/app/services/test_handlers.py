# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Event handler tests, with the AGS fulfillment call replaced by a fake."""

import asyncio
import io
import json
import logging
from typing import Any, Dict, List, Optional

import pytest
from grpc import StatusCode
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode as SpanStatusCode

from account_pb2 import UserLoggedIn, UserThirdPartyLoggedIn
from observability import attributes as attr
from observability.logging import JsonFormatter

from . import login_handler, third_party_login_handler
from .entitlement import GrantEntitlementError

NAMESPACE = "mygame"
ITEM_ID = "item-1"

HANDLERS = [
    pytest.param(
        login_handler, login_handler.AsyncLoginHandlerService, UserLoggedIn,
        "LoginHandler.OnMessage", id="login",
    ),
    pytest.param(
        third_party_login_handler,
        third_party_login_handler.AsyncThirdPartyLoginHandlerService,
        UserThirdPartyLoggedIn, "ThirdPartyLoginHandler.OnMessage", id="third-party",
    ),
]


class Aborted(Exception):
    """Raised by FakeContext.abort, as grpc.aio's ServicerContext.abort raises."""

    def __init__(self, code: StatusCode, details: str) -> None:
        super().__init__(details)
        self.code = code
        self.details = details


class FakeContext:
    async def abort(self, code: StatusCode, details: str) -> None:
        raise Aborted(code, details)


@pytest.fixture(name="spans", scope="module")
def fixture_spans():
    """The global tracer provider, which start_span uses, exporting into memory.

    OpenTelemetry lets the global provider be set only once per process, so it is set here once
    and cleared between tests.
    """
    exporter = InMemorySpanExporter()
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


@pytest.fixture(name="finished")
def fixture_finished(spans):
    spans.clear()
    return spans


@pytest.fixture(name="log")
def fixture_log():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("handler-test")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    def lines() -> List[Dict[str, Any]]:
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    return logger, lines


@pytest.fixture(name="grants")
def fixture_grants(monkeypatch):
    """Replace grant_entitlement in both handler modules; set .error to make it fail."""

    class Grants:
        error: Optional[Exception] = None
        calls: List[Dict[str, str]] = []

    grants = Grants()
    grants.calls = []

    def fake_grant(sdk, namespace, user_id, item_id):
        grants.calls.append({"namespace": namespace, "user_id": user_id, "item_id": item_id})
        if grants.error:
            raise grants.error

    monkeypatch.setattr(login_handler, "grant_entitlement", fake_grant)
    monkeypatch.setattr(third_party_login_handler, "grant_entitlement", fake_grant)
    return grants


def make_event(event_type, namespace: str = NAMESPACE, trace_id: str = "ags-trace-1"):
    return event_type(
        id="event-1",
        name="userLoggedIn",
        namespace=namespace,
        user_id="user-1",
        trace_id=trace_id,
        client_id="client-secret-ish",
    )


@pytest.mark.parametrize("module, service_type, event_type, span_name", HANDLERS)
def test_handles_event_with_identity_on_span_and_logs(
    module, service_type, event_type, span_name, finished, log, grants
) -> None:
    logger, lines = log
    service = service_type(namespace=NAMESPACE, item_id_to_grant=ITEM_ID, logger=logger)

    asyncio.run(service.OnMessage(make_event(event_type), FakeContext()))

    assert grants.calls == [{"namespace": NAMESPACE, "user_id": "user-1", "item_id": ITEM_ID}]

    (span,) = finished.get_finished_spans()
    assert span.name == span_name
    assert span.status.status_code == SpanStatusCode.UNSET
    assert dict(span.attributes) == {
        attr.EXTEND_OPERATION: "OnMessage",
        attr.MESSAGING_MESSAGE_ID: "event-1",
        attr.EVENT_NAME: "userLoggedIn",
        attr.AGS_NAMESPACE: NAMESPACE,
        attr.AGS_USER_ID: "user-1",
        attr.AGS_TRACE_ID: "ags-trace-1",
    }

    (line,) = lines()
    assert line["message"] == "received an event"
    assert line["trace_id"] == format(span.context.trace_id, "032x")
    # The AGS trace ID is kept apart from the OTel trace ID.
    assert line[attr.AGS_TRACE_ID] == "ags-trace-1"
    assert line[attr.AGS_USER_ID] == "user-1"
    # Nothing from the payload or the rest of the envelope.
    assert "client-secret-ish" not in json.dumps(line)


@pytest.mark.parametrize("module, service_type, event_type, span_name", HANDLERS)
def test_tags_server_span_with_namespace_and_user(
    module, service_type, event_type, span_name, finished, log, grants
) -> None:
    logger, _ = log
    service = service_type(namespace=NAMESPACE, item_id_to_grant=ITEM_ID, logger=logger)

    async def call_under_server_span() -> None:
        # Stands in for the SERVER span the gRPC instrumentation starts around the handler.
        tracer = trace.get_tracer("test")
        with tracer.start_as_current_span("server", kind=trace.SpanKind.SERVER):
            await service.OnMessage(make_event(event_type), FakeContext())

    asyncio.run(call_under_server_span())

    spans = {span.name: span for span in finished.get_finished_spans()}
    server = spans["server"]
    assert server.attributes[attr.AGS_NAMESPACE] == NAMESPACE
    assert server.attributes[attr.AGS_USER_ID] == "user-1"
    assert spans[span_name].parent.span_id == server.context.span_id


@pytest.mark.parametrize("module, service_type, event_type, span_name", HANDLERS)
def test_omits_ags_trace_id_when_the_event_has_none(
    module, service_type, event_type, span_name, finished, log, grants
) -> None:
    logger, _ = log
    service = service_type(namespace=NAMESPACE, item_id_to_grant=ITEM_ID, logger=logger)

    asyncio.run(service.OnMessage(make_event(event_type, trace_id=""), FakeContext()))

    (span,) = finished.get_finished_spans()
    assert attr.AGS_TRACE_ID not in span.attributes


@pytest.mark.parametrize("module, service_type, event_type, span_name", HANDLERS)
def test_ignores_events_from_another_namespace(
    module, service_type, event_type, span_name, finished, log, grants
) -> None:
    logger, _ = log
    service = service_type(namespace=NAMESPACE, item_id_to_grant=ITEM_ID, logger=logger)

    asyncio.run(service.OnMessage(make_event(event_type, namespace="other"), FakeContext()))

    assert not grants.calls
    (span,) = finished.get_finished_spans()
    assert span.status.status_code == SpanStatusCode.UNSET


@pytest.mark.parametrize("module, service_type, event_type, span_name", HANDLERS)
def test_grant_failure_is_recorded_once_and_aborts_internal(
    module, service_type, event_type, span_name, finished, log, grants
) -> None:
    logger, lines = log
    grants.error = GrantEntitlementError(
        "POST https://host/fulfillment?token=s3cret failed", "HttpResponse"
    )
    service = service_type(namespace=NAMESPACE, item_id_to_grant=ITEM_ID, logger=logger)

    with pytest.raises(Aborted) as aborted:
        asyncio.run(service.OnMessage(make_event(event_type), FakeContext()))

    assert aborted.value.code == StatusCode.INTERNAL
    # A constant, so the SERVER span's status description stays low-cardinality.
    assert aborted.value.details == "failed to grant entitlement"

    (span,) = finished.get_finished_spans()
    assert span.status.status_code == SpanStatusCode.ERROR
    assert span.status.description == "failed to grant entitlement"
    assert span.attributes[attr.ERROR_TYPE] == "HttpResponse"
    exceptions = [e for e in span.events if e.name == "exception"]
    assert len(exceptions) == 1

    errors = [line for line in lines() if line["level"] == "error"]
    assert len(errors) == 1
    assert errors[0]["message"] == "failed to grant entitlement"
    assert errors[0]["trace_id"] == format(span.context.trace_id, "032x")
    assert "s3cret" not in errors[0]["error"]
