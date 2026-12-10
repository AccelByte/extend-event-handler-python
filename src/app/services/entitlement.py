# Copyright (c) 2023 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

from accelbyte_py_sdk import AccelByteSDK

import accelbyte_py_sdk.api.platform as platform_service
import accelbyte_py_sdk.api.platform.models as platform_models


class GrantEntitlementError(Exception):
    """Granting the item failed."""

    def __init__(self, message: str, error_type: str) -> None:
        super().__init__(message)
        # The AGS SDK returns errors as objects rather than raising them; error.type reports the
        # SDK's own type name, not this wrapper's.
        self.error_type = error_type


def grant_entitlement(
    sdk: AccelByteSDK,
    namespace: str,
    user_id: str,
    item_id: str,
) -> None:
    """Grant one unit of the item to the user.

    Raises GrantEntitlementError on failure. It does not record or log the failure: the handler
    that catches it does, once.
    """
    fulfillment_result, error = platform_service.fulfill_item(
        user_id=user_id,
        body=platform_models.FulfillmentRequest.create(
            quantity=1,
            item_id=item_id,
            source=platform_models.FulfillmentRequestSourceEnum.REWARD,
        ),
        namespace=namespace,
        sdk=sdk,
    )
    if error:
        raise GrantEntitlementError(str(error), type(error).__name__)
    if not fulfillment_result or not fulfillment_result.entitlement_summaries:
        raise GrantEntitlementError("could not grant item to user", "GrantEntitlementError")
