"""Media that the AntiNSFW filter flagged, kept so a moderator can review it.

The message itself is deleted, so the stored file_id and file_unique_id are the
only remaining handle on the content that triggered the filter.
"""

from datetime import datetime, timedelta

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Float,
    Integer,
    String,
    UnicodeText,
    delete,
)

from Database.sql import BASE, SESSION, unit_of_work_guard

# A spam wave must not grow this table forever; older rows are pruned as new
# ones arrive, so no separate cleanup job is needed.
RETENTION_DAYS = 30


class FlaggedMedia(BASE):
    __tablename__ = "nsfw_flagged_media"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(String(64), nullable=False, index=True)
    message_id = Column(BigInteger)
    user_id = Column(BigInteger)
    file_id = Column(UnicodeText)
    file_unique_id = Column(String(128))
    media_type = Column(String(16))
    nsfw_score = Column(Float)
    created = Column(DateTime, default=datetime.now)

    def __init__(
        self,
        chat_id,
        message_id,
        user_id,
        file_id,
        file_unique_id,
        media_type,
        nsfw_score,
    ):
        self.chat_id = str(chat_id)
        self.message_id = message_id
        self.user_id = user_id
        self.file_id = file_id
        self.file_unique_id = file_unique_id
        self.media_type = media_type
        self.nsfw_score = nsfw_score
        self.created = datetime.now()

    def __repr__(self):
        return f"<flagged media {self.file_unique_id} in {self.chat_id}>"


@unit_of_work_guard
def log_flagged_media(
    chat_id,
    message_id,
    user_id,
    file_id,
    file_unique_id,
    media_type,
    nsfw_score,
):
    SESSION.add(
        FlaggedMedia(
            chat_id=chat_id,
            message_id=message_id,
            user_id=user_id,
            file_id=file_id,
            file_unique_id=file_unique_id,
            media_type=media_type,
            nsfw_score=nsfw_score,
        )
    )
    SESSION.execute(
        delete(FlaggedMedia).where(
            FlaggedMedia.created < datetime.now() - timedelta(days=RETENTION_DAYS)
        )
    )
    SESSION.commit()
