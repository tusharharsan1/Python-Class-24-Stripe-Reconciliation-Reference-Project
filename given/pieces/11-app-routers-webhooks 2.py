from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse

from app.core.errors import InvalidWebhookError
from app.routers.payments import get_payment_service
from app.services.payment_service import PaymentService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


# One door for every gateway: /webhooks/razorpay, /webhooks/stripe. The gateway calls it from its own server.
# No current_user here: the gateway has no login token, the signature is the proof.
# 400 for a bad signature. 200 for everything else that is not our failure, so the gateway does not call again for
# nothing. If we fail ourselves (the gateway does not answer our question), the answer is 5xx and the gateway calls again.
@router.post("/{gateway}", response_class=PlainTextResponse)
async def receive(gateway: str, request: Request, service: PaymentService = Depends(get_payment_service)):
    payment_gateway = service.gateways.get(gateway)  # an unknown name is a 400
    raw_body = await request.body()  # the exact bytes: the signature was made from them
    try:
        event = payment_gateway.parse_event(raw_body, request.headers)
    except InvalidWebhookError as error:
        return PlainTextResponse(str(error), status_code=400)
    if event is None:
        return "Ignored"
    return await service.handle_event(payment_gateway.name, event, raw_body)
