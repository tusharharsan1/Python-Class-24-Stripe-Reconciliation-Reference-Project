# We ask the gateway what happened, and our payment follows.
@router.post("/{payment_id}/sync", response_model=PaymentOut)
async def sync_payment(payment_id: uuid.UUID, user: dict = Depends(current_user),
                       service: PaymentService = Depends(get_payment_service)):
    return await service.sync(await service.get(user["sub"], payment_id))
