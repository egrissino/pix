from dataclasses import dataclass
from uuid import UUID

from server.auth import Auth
from server.db import Params


@dataclass
class ShareAccess:
    link_id: UUID
    owner_id: UUID
    album_id: UUID | None
    allow_download: bool
    show_metadata: bool


@dataclass
class Requester:
    auth: Auth | None = None
    share: ShareAccess | None = None

    @property
    def user_id(self) -> UUID | None:
        return self.auth.user_id if self.auth else None


def album_access_clause(user_id: UUID, params: Params, alias: str = "al", *, editor: bool = False) -> str:
    user = params.add(user_id)
    role = " AND au.role = 'editor'" if editor else ""
    return (
        f"({alias}.owner_id = {user} OR EXISTS (SELECT 1 FROM album_users au "
        f"WHERE au.album_id = {alias}.id AND au.user_id = {user}{role}))"
    )


def readable_asset_clause(requester: Requester, params: Params, alias: str = "a") -> str:
    still = f"{alias}_still"
    return (
        f"({direct_readable_clause(requester, params, alias)} OR EXISTS (SELECT 1 FROM assets {still} "
        f"WHERE {still}.live_photo_video_id = {alias}.id AND {direct_readable_clause(requester, params, still)}))"
    )


def direct_readable_clause(requester: Requester, params: Params, alias: str) -> str:
    if requester.share:
        share = requester.share
        if share.album_id:
            return (
                f"({alias}.deleted_at IS NULL AND EXISTS (SELECT 1 FROM album_assets aa "
                f"WHERE aa.asset_id = {alias}.id AND aa.album_id = {params.add(share.album_id)}))"
            )
        return (
            f"({alias}.deleted_at IS NULL AND EXISTS (SELECT 1 FROM shared_link_assets sla "
            f"WHERE sla.asset_id = {alias}.id AND sla.link_id = {params.add(share.link_id)}))"
        )
    user = params.add(requester.auth.user_id)
    return (
        f"({alias}.owner_id = {user} OR ({alias}.deleted_at IS NULL AND EXISTS ("
        f"SELECT 1 FROM album_assets aa JOIN albums al ON al.id = aa.album_id WHERE aa.asset_id = {alias}.id "
        f"AND (al.owner_id = {user} OR EXISTS (SELECT 1 FROM album_users au WHERE au.album_id = al.id "
        f"AND au.user_id = {user})))))"
    )
