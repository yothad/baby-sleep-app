"""Baby details (#455): sex, milk, solids and a free note, as a parent answered them.

The four answers are columns of the ``babies`` row (``models.Baby``), so they go with it.
Who may do what is decided before this service runs: reading needs ``read_access``
(parents, and consultants until their access ends), saving needs ``write_access``
(parents only). Adding a baby with the answers is ``family.create_baby``, which uses
``apply`` so both ways save them the same.

Privacy: the note is a parent's free text about their child. Nothing here logs it, and it
is kept out of Sentry (``services.private_events`` drops the request body and the frame
variables of these requests; ``schemas.BabyDetailsIn`` also hides it from its repr).
"""

from sqlalchemy.orm import Session

from baby_sleep.models import Baby, utcnow
from baby_sleep.schemas import BabyDetailsIn, BabyDetailsOut


def details_out(baby: Baby) -> BabyDetailsOut:
    """The baby's four answers and when a parent last saved them."""
    return BabyDetailsOut(
        sex=baby.sex,
        milk=baby.milk,
        solids=baby.solids,
        note=baby.details_note,
        saved_at=baby.details_saved_at,
    )


class BabyDetailsService:
    """Saves a baby's answers. The caller has checked that the person is a parent."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def apply(self, baby: Baby, details: BabyDetailsIn) -> None:
        """Copy all four answers onto ``baby`` (a ``None`` clears one) and mark them saved
        now, also when every answer is blank: the parent was asked and chose to skip, so
        slice 2's pop-up won't ask again. Doesn't commit."""
        baby.sex = details.sex
        baby.milk = details.milk
        baby.solids = details.solids
        baby.details_note = details.note
        baby.details_saved_at = utcnow()

    def save(self, baby: Baby, details: BabyDetailsIn) -> Baby:
        """Replace the baby's answers and commit. Two parents saving at once: each save is
        one UPDATE of the whole set, so the last one wins and no mix of the two is kept."""
        self.apply(baby, details)
        self.db.commit()
        return baby
