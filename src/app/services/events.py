# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

from typing import Dict, Protocol

from opentelemetry import trace

from observability import attributes as attr


class Event(Protocol):
    """The envelope every AGS event message shares; the generated messages satisfy it."""

    id: str
    name: str
    namespace: str
    user_id: str
    trace_id: str


def tag_event(
    span: trace.Span, event: Event, server_span: trace.Span
) -> Dict[str, str]:
    """Record the event's identity on the span, and return the same fields for the log lines.

    Only identifiers are recorded, never the event payload. Bind the returned fields with
    ``obs.bind(**fields)`` so every line logged while handling the event carries them.

    ``server_span`` is the gRPC SERVER span the instrumentation started for this call. The
    instrumentation cannot know the event's namespace or user, so they are added to it here: every
    SERVER span must carry ags.namespace, and ags.user.id when acting for a user.

    The event's traceId is the AGS trace ID (X-Ab-TraceID). It is kept as ags.trace_id and never
    replaces the OTel trace ID.
    """
    server_span.set_attributes(
        {
            attr.AGS_NAMESPACE: event.namespace,
            attr.AGS_USER_ID: event.user_id,
        }
    )

    fields = {
        attr.MESSAGING_MESSAGE_ID: event.id,
        attr.EVENT_NAME: event.name,
        attr.AGS_NAMESPACE: event.namespace,
        attr.AGS_USER_ID: event.user_id,
    }
    if event.trace_id:
        fields[attr.AGS_TRACE_ID] = event.trace_id

    span.set_attributes(fields)
    return fields
