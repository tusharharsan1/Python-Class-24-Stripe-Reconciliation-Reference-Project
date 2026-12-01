class AppError(Exception):
    status_code = 500


class NotAuthenticatedError(AppError):
    status_code = 401


class ForbiddenError(AppError):
    status_code = 403


class PaymentNotFoundError(AppError):
    status_code = 404


class AuthServiceError(AppError):
    status_code = 503


class IllegalMoveError(AppError):
    status_code = 409


class KeyReusedError(AppError):
    status_code = 409


class UnknownGatewayError(AppError):
    status_code = 400


class RefundNotAllowedError(AppError):
    status_code = 409


class InvalidWebhookError(Exception):
    """A webhook call whose signature is wrong. The door answers 400."""
