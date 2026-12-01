import pytest

from app.core.errors import IllegalMoveError
from app.db.models import Payment, PaymentStatus as S

ALLOWED = {(S.CREATED, S.PENDING), (S.CREATED, S.FAILED), (S.PENDING, S.PAID), (S.PENDING, S.EXPIRED), (S.PENDING, S.CANCELLED),
           (S.PAID, S.PARTIALLY_REFUNDED), (S.PAID, S.REFUNDED), (S.PARTIALLY_REFUNDED, S.REFUNDED)}


@pytest.mark.parametrize("current", list(S))
@pytest.mark.parametrize("next_status", list(S))
def test_only_the_arrows_of_the_picture_are_allowed(current, next_status):
    assert current.can_move_to(next_status) == ((current, next_status) in ALLOWED)


def test_the_row_refuses_a_move_that_is_not_an_arrow():
    payment = Payment(status=S.CREATED)
    payment.status = S.PENDING
    payment.status = S.PAID
    with pytest.raises(IllegalMoveError, match="cannot move from PAID to PENDING"):
        payment.status = S.PENDING
    assert payment.status == S.PAID
