    @staticmethod
    def status_of(session: dict) -> GatewayStatus:
        match session["status"]:
            case "complete":
                return GatewayStatus.PAID if session.get("payment_status") == "paid" else GatewayStatus.OPEN
            case "expired":
                return GatewayStatus.EXPIRED
            case _:
                return GatewayStatus.OPEN
