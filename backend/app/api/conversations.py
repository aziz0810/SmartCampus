"""Authenticated candidate conversation endpoints & visitor session claiming."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.auth.dependencies import CandidateUser, CurrentUser
from app.db import get_db
from app.schemas.conversations import (
    ClaimVisitorSessionRequest,
    ClaimVisitorSessionResponse,
    ConversationCreate,
    ConversationDetailOut,
    ConversationMessageCreate,
    ConversationMessageOut,
    ConversationSummaryOut,
)
from app.services.conversations import (
    ConversationNotFound,
    ExplicitConsentRequired,
    VisitorSessionAlreadyClaimed,
    VisitorSessionExpired,
    VisitorSessionNotFound,
    VisitorSessionOwnershipError,
    add_candidate_message,
    claim_visitor_session,
    create_candidate_conversation,
    delete_candidate_conversation,
    get_conversation_for_user,
    list_candidate_conversations,
)

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


def _detail_out(conv, messages) -> ConversationDetailOut:
    return ConversationDetailOut(
        id=conv.id,
        candidate_id=conv.candidate_id,
        visitor_session_id=conv.visitor_session_id,
        title=conv.title,
        channel=conv.channel,
        language=conv.language,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[ConversationMessageOut.model_validate(m) for m in messages],
    )


@router.post(
    "/claim-visitor-session",
    response_model=ClaimVisitorSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
def claim_session_endpoint(
    payload: ClaimVisitorSessionRequest,
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
    response: Response,
) -> ClaimVisitorSessionResponse:
    """Associate a temporary guest session to the authenticated candidate's profile."""
    try:
        conv, messages, imported_count, already_claimed = claim_visitor_session(
            db,
            user=user,
            visitor_session_id=payload.visitor_session_id,
            visitor_access_token=payload.visitor_access_token,
            consent=payload.consent,
        )
    except ExplicitConsentRequired as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Votre accord explicite est requis pour associer cette conversation.",
        ) from exc
    except VisitorSessionNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session visiteur introuvable.",
        ) from exc
    except VisitorSessionOwnershipError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Impossible de vérifier que cette session visiteur vous appartient.",
        ) from exc
    except VisitorSessionExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Cette session visiteur a expiré.",
        ) from exc
    except VisitorSessionAlreadyClaimed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cette session visiteur est déjà associée à un autre compte.",
        ) from exc

    if already_claimed:
        response.status_code = status.HTTP_200_OK
    return ClaimVisitorSessionResponse(
        conversation=_detail_out(conv, messages),
        messages_imported=imported_count,
        already_claimed=already_claimed,
    )


@router.get("", response_model=list[ConversationSummaryOut])
def list_my_conversations(
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
) -> list[ConversationSummaryOut]:
    rows = list_candidate_conversations(db, user)
    return [
        ConversationSummaryOut(
            id=conv.id,
            candidate_id=conv.candidate_id,
            visitor_session_id=conv.visitor_session_id,
            title=conv.title,
            channel=conv.channel,
            language=conv.language,
            message_count=count,
            created_at=conv.created_at,
            updated_at=conv.updated_at,
        )
        for conv, count in rows
    ]


@router.post("", response_model=ConversationDetailOut, status_code=status.HTTP_201_CREATED)
def create_my_conversation(
    payload: ConversationCreate,
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
) -> ConversationDetailOut:
    conv = create_candidate_conversation(
        db,
        user=user,
        title=payload.title,
        channel=payload.channel,
        language=payload.language,
    )
    return _detail_out(conv, [])


@router.get("/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(
    conversation_id: int,
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
) -> ConversationDetailOut:
    try:
        conv, messages = get_conversation_for_user(
            db, user=user, conversation_id=conversation_id
        )
    except ConversationNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        ) from exc
    return _detail_out(conv, messages)


@router.post(
    "/{conversation_id}/messages",
    response_model=ConversationMessageOut,
    status_code=status.HTTP_201_CREATED,
)
def append_conversation_message(
    conversation_id: int,
    payload: ConversationMessageCreate,
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
) -> ConversationMessageOut:
    try:
        msg = add_candidate_message(
            db, user=user, conversation_id=conversation_id, content=payload.content
        )
    except ConversationNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        ) from exc
    return ConversationMessageOut.model_validate(msg)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: int,
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    try:
        delete_candidate_conversation(db, user=user, conversation_id=conversation_id)
    except ConversationNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
