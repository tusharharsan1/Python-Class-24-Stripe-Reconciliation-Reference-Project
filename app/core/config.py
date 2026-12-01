from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    database_url: str
    sql_echo: bool = False
    razorpay_base_url: str = "https://api.razorpay.com"
    razorpay_key_id: str = ""  # read from the variable RAZORPAY_KEY_ID, never written in a file
    razorpay_key_secret: str = ""  # read from the variable RAZORPAY_KEY_SECRET, never written in a file
    razorpay_webhook_secret: str = ""  # the webhook has its own secret, set in the Razorpay dashboard with the webhook
    stripe_base_url: str = "https://api.stripe.com"
    stripe_secret_key: str = ""  # read from the variable STRIPE_SECRET_KEY (a test key starts with sk_test_)
    stripe_webhook_secret: str = ""  # whsec_..., shown by the Stripe CLI: stripe listen --print-secret
    stripe_webhook_tolerance_seconds: int = 300  # an older webhook call is refused, so an old copy cannot be sent again
    stripe_session_expiry_minutes: int = 31  # Stripe wants at least 30; our call takes a moment
    payment_link_expiry_minutes: int = 30  # Razorpay wants at least 15
    payment_callback_url: str = "http://localhost:8002/api/v1/payments/callback"
    reconcile_interval_seconds: int = 300  # how often the job asks about waiting payments (0 = the job does not run)
    reconcile_min_age_minutes: int = 10  # how old a PENDING payment must be before the job asks about it
    auth_jwks_url: str = "http://localhost:8001/.well-known/jwks.json"  # the same token check as the catalog
    auth_issuer: str = "userauthservice"
    auth_audience: str = "shopnest-api"


settings = Settings()
