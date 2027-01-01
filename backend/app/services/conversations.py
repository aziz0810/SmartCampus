"""Service layer for permanent candidate conversations and visitor session claiming."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.roles import effective_staff_permissions, is_candidate_role
from app.models.applications import (
    CandidateProfile,
    Conversation,
    ConversationMessage,
    EquivalenceRequest,
    Preregistration,
)
from app.models.catalog import Formation
from app.models.identity import AppUser
from app.models.visitor import VisitorMessage, VisitorSession
from app.services.visitor_sessions import _token_hash


class ExplicitConsentRequired(Exception):
    pass


class VisitorSessionNotFound(Exception):
    pass


class VisitorSessionOwnershipError(Exception):
    pass


class VisitorSessionExpired(Exception):
    pass


class VisitorSessionAlreadyClaimed(Exception):
    pass


class ConversationNotFound(Exception):
    pass


def ensure_candidate_profile(db: Session, user_id: int) -> CandidateProfile:
    profile = db.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == user_id)
    )
    if profile is None:
        profile = CandidateProfile(user_id=user_id)
        db.add(profile)
        db.flush()
    return profile


def _derive_title(messages: list[VisitorMessage]) -> str:
    for msg in messages:
        if msg.role == "user" and msg.content.strip():
            first_line = " ".join(msg.content.strip().split())
            return first_line[:77] + "..." if len(first_line) > 80 else first_line
    return "Conversation importée"


def claim_visitor_session(
    db: Session,
    *,
    user: AppUser,
    visitor_session_id: uuid.UUID,
    visitor_access_token: str,
    consent: bool,
) -> tuple[Conversation, list[ConversationMessage], int, bool]:
    """Associate an anonymous visitor session to an authenticated candidate profile.

    Security & business checks:
    1. Explicit user consent (``consent=True``) is required.
    2. Visitor session must exist.
    3. Visitor session ownership is verified in constant time via ``visitor_access_token``
       against ``visitor_session.token_hash``.
    4. Visitor session must not be expired.
    5. A visitor session cannot be stolen by another candidate (``409`` if already
       linked to another account; idempotent ``already_claimed=True`` for the same owner).
    6. Migrates all temporary ``visitor_message`` rows into permanent
       ``conversation`` + ``conversation_message`` rows and ensures ``candidate_profile`` exists.
    """
    if not consent:
        raise ExplicitConsentRequired

    visitor_session = db.scalar(
        select(VisitorSession)
        .where(VisitorSession.id == visitor_session_id)
        .with_for_update()
    )
    if visitor_session is None:
        raise VisitorSessionNotFound

    # Verify session ownership BEFORE checking expiry so an attacker cannot probe/purge
    # another visitor's session.
    if not secrets.compare_digest(
        visitor_session.token_hash, _token_hash(visitor_access_token)
    ):
        raise VisitorSessionOwnershipError

    expires_at = visitor_session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        # Only purge if no permanent conversation already references it (though FK is SET NULL)
        db.delete(visitor_session)
        db.commit()
        raise VisitorSessionExpired

    existing_conv = db.scalar(
        select(Conversation).where(Conversation.visitor_session_id == visitor_session.id)
    )
    if existing_conv is not None:
        if existing_conv.candidate_id != user.id:
            raise VisitorSessionAlreadyClaimed
        existing_msgs = list(
            db.scalars(
                select(ConversationMessage)
                .where(ConversationMessage.conversation_id == existing_conv.id)
                .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
            ).all()
        )
        return existing_conv, existing_msgs, 0, True

    ensure_candidate_profile(db, user.id)

    visitor_messages = list(
        db.scalars(
            select(VisitorMessage)
            .where(VisitorMessage.session_id == visitor_session.id)
            .order_by(VisitorMessage.created_at.asc(), VisitorMessage.id.asc())
        ).all()
    )

    conversation = Conversation(
        candidate_id=user.id,
        visitor_session_id=visitor_session.id,
        channel="texte",
        title=_derive_title(visitor_messages),
    )
    db.add(conversation)
    db.flush()

    copied_messages: list[ConversationMessage] = []
    for vm in visitor_messages:
        cm = ConversationMessage(
            conversation_id=conversation.id,
            role=vm.role,
            content=vm.content,
            sources=vm.sources,
            created_at=vm.created_at,
        )
        db.add(cm)
        copied_messages.append(cm)

    db.commit()
    db.refresh(conversation)
    for cm in copied_messages:
        db.refresh(cm)
    return conversation, copied_messages, len(copied_messages), False


def list_candidate_conversations(
    db: Session, user: AppUser
) -> list[tuple[Conversation, int]]:
    rows = db.execute(
        select(Conversation, func.count(ConversationMessage.id))
        .outerjoin(
            ConversationMessage,
            ConversationMessage.conversation_id == Conversation.id,
        )
        .where(Conversation.candidate_id == user.id)
        .group_by(Conversation.id)
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
    ).all()
    return [(conv, int(count)) for conv, count in rows]


def create_candidate_conversation(
    db: Session,
    *,
    user: AppUser,
    title: str | None = None,
    channel: str = "texte",
    language: str | None = None,
) -> Conversation:
    ensure_candidate_profile(db, user.id)
    conv = Conversation(
        candidate_id=user.id,
        channel=channel,
        language=language,
        title=title or "Nouvelle conversation",
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def _responsible_can_read_candidate_conversation(
    db: Session, staff: AppUser, candidate_id: int
) -> bool:
    perms = effective_staff_permissions(db, staff)
    if not perms:
        return False
    # Only global admins (no institution scope) may read conversations across institutions.
    if staff.institution_id is None and "administration" in perms:
        return True
    if staff.institution_id is None:
        return False
    # Scoped staff may read conversations of candidates with an application in their institution
    has_prereq = db.scalar(
        select(Preregistration.id)
        .join(Formation, Formation.id == Preregistration.formation_id)
        .where(
            Preregistration.candidate_id == candidate_id,
            Formation.institution_id == staff.institution_id,
        )
        .limit(1)
    )
    if has_prereq is not None:
        return True
    has_equiv = db.scalar(
        select(EquivalenceRequest.id)
        .join(Formation, Formation.id == EquivalenceRequest.target_formation_id)
        .where(
            EquivalenceRequest.candidate_id == candidate_id,
            Formation.institution_id == staff.institution_id,
        )
        .limit(1)
    )
    return has_equiv is not None


def get_conversation_for_user(
    db: Session, *, user: AppUser, conversation_id: int
) -> tuple[Conversation, list[ConversationMessage]]:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise ConversationNotFound

    if is_candidate_role(user.role.code):
        if conv.candidate_id != user.id:
            # Never reveal existence of another candidate's conversation
            raise ConversationNotFound
    else:
        if not _responsible_can_read_candidate_conversation(db, user, conv.candidate_id):
            raise ConversationNotFound

    messages = list(
        db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conv.id)
            .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
        ).all()
    )
    return conv, messages


def add_candidate_message(
    db: Session, *, user: AppUser, conversation_id: int, content: str
) -> ConversationMessage:
    conv = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.candidate_id == user.id,
        )
    )
    if conv is None:
        raise ConversationNotFound

    msg = ConversationMessage(
        conversation_id=conv.id,
        role="user",
        content=content,
    )
    conv.updated_at = datetime.now(timezone.utc)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def delete_candidate_conversation(
    db: Session, *, user: AppUser, conversation_id: int
) -> None:
    conv = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.candidate_id == user.id,
        )
    )
    if conv is None:
        raise ConversationNotFound
    db.delete(conv)
    db.commit()
