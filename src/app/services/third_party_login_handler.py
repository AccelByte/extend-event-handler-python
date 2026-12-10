# Copyright (c) 2023 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

import grpc
from logging import Logger
from typing import Optional

from accelbyte_py_sdk import AccelByteSDK

from google.protobuf.empty_pb2 import Empty

import observability as obs

from .entitlement import GrantEntitlementError, grant_entitlement
from .events import tag_event

from account_pb2 import (
    UserThirdPartyLoggedIn,
    DESCRIPTOR,
)
from account_pb2_grpc import UserAuthenticationUserThirdPartyLoggedInServiceServicer


class AsyncThirdPartyLoginHandlerService(UserAuthenticationUserThirdPartyLoggedInServiceServicer):
    full_name: str = DESCRIPTOR.services_by_name[
        "UserAuthenticationUserThirdPartyLoggedInService"
    ].full_name

    def __init__(
        self,
        namespace: str,
        item_id_to_grant: str,
        sdk: Optional[AccelByteSDK] = None,
        logger: Optional[Logger] = None,
    ) -> None:
        self.namespace = namespace
        self.item_id_to_grant = item_id_to_grant
        self.sdk = sdk
        self.logger = logger if logger is not None else obs.get_logger(__name__)

    async def OnMessage(self, request: UserThirdPartyLoggedIn, context):
        # The gRPC SERVER span, started by the instrumentation before this handler runs.
        server_span = obs.current_span()

        # Span name is [package.]Type.Method, identical across languages.
        with obs.start_span(
            "ThirdPartyLoginHandler.OnMessage",
            attributes={obs.attributes.EXTEND_OPERATION: "OnMessage"},
        ) as span:
            # The event's identity, never its payload, on the span and on every line logged below.
            with obs.bind(**tag_event(span, request, server_span)):
                self.logger.info("received an event")

                if request.namespace != self.namespace:
                    self.logger.debug("ignored an event from another namespace")
                    return Empty()

                try:
                    grant_entitlement(
                        self.sdk, self.namespace, request.user_id, self.item_id_to_grant
                    )
                except GrantEntitlementError as exc:
                    # Recorded and logged once, here, where the failure is handled. The abort
                    # detail is a constant: the error text is on the span and the log line, and
                    # would make the SERVER span's status description high-cardinality.
                    obs.record_error(self.logger, exc, "failed to grant entitlement")
                    await context.abort(
                        grpc.StatusCode.INTERNAL, "failed to grant entitlement"
                    )
                    return  # Never reached, but needed for type checking

                return Empty()
