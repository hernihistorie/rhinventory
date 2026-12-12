from collections.abc import Collection
from datetime import datetime
from typing import TypedDict

from flask import url_for
import markdown
from markupsafe import Markup
from sqlalchemy import func, or_, select, union_all
from sqlalchemy.orm import selectinload

from rhinventory.extensions import db
from rhinventory.db import Asset, File, IMAGE_CATEGORIES
from rhinventory.models.asset_attributes import AssetTag
from rhinventory.models.enums import PUBLIC_PRIVACIES
from rhinventory.models.log import LogItem


# Files without a thumbnail can only be shown as they are, which rules out formats like TIFF
BROWSER_IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')


class PublicSearchAsset(TypedDict):
    id: int
    slug: str
    name: str
    name_cs: str | None
    name_en: str | None
    code: str
    product_codes: list[str]
    serial: str | None
    description: str | None
    description_cs: str | None
    description_en: str | None
    note: str | None
    model: str | None
    tags: list[str]
    companies: list[str]
    platforms: list[str]
    mediums: list[str]
    image: str | None
    # ISO date and time without a time zone, for the sitemap of herniarchiv.cz
    updated_at: str | None


class PublicSearchTag(TypedDict):
    id: int
    name: str
    description: str | None
    url: str | None
    list_path: str
    is_featured: bool
    is_collection: bool
    is_project: bool
    is_post: bool


class PublicSearchData(TypedDict):
    assets: list[PublicSearchAsset]
    tags: list[PublicSearchTag]


def markdown_to_text(text: str | None) -> str | None:
    if not text:
        return None
    return Markup(markdown.markdown(text)).striptags()


def image_path(file_id: int, filepath: str, has_thumbnail: bool) -> str | None:
    """Path of an image file that browsers can show: its thumbnail, else the file itself.
    None if neither is possible."""
    if has_thumbnail:
        return f'/files/{file_id}/thumb'
    if filepath.lower().endswith(BROWSER_IMAGE_EXTENSIONS):
        return f'/files/{file_id}'
    return None


def get_primary_image_paths(asset_ids: Collection[int] | None = None) -> dict[int, str]:
    """Paths of the images to show for assets, respecting the privacy of files.
    Without `asset_ids`, for all assets."""
    query = (
        select(File.asset_id, File.id, File.filepath, File.has_thumbnail)
        .where(
            File.asset_id != None,
            File.category.in_(IMAGE_CATEGORIES),
            File.privacy.in_(PUBLIC_PRIVACIES),
            or_(File.is_deleted == False, File.is_deleted == None),
        )
        .order_by(File.asset_id, File.primary.desc(), File.has_thumbnail.desc(), File.filepath.asc())
    )
    if asset_ids is not None:
        query = query.where(File.asset_id.in_(asset_ids))
    files = db.session.execute(query)

    paths: dict[int, str] = {}
    for asset_id, file_id, filepath, has_thumbnail in files:
        if asset_id in paths:
            continue
        path = image_path(file_id, filepath, has_thumbnail)
        if path:
            paths[asset_id] = path
    return paths


def get_last_changes() -> dict[int, datetime]:
    """The time of the last change of each asset or of one of its files, from the log.
    Assets without log items are not in the result."""
    asset_changes = (
        select(LogItem.object_id.label('asset_id'), LogItem.datetime)
        .where(LogItem.table == 'Asset')
    )
    file_changes = (
        select(File.asset_id.label('asset_id'), LogItem.datetime)
        .join(File, File.id == LogItem.object_id)
        .where(LogItem.table == 'File', File.asset_id != None)
    )
    changes = union_all(asset_changes, file_changes).subquery()
    rows = db.session.execute(
        select(changes.c.asset_id, func.max(changes.c.datetime)).group_by(changes.c.asset_id)
    )
    return {asset_id: changed_at for asset_id, changed_at in rows}


def updated_at(asset: Asset, last_change: datetime | None) -> str | None:
    """The time of the last change of the asset: the latest of its last logged change, the
    time when it became public and the time when it was created.  None if none is known."""
    times = [time for time in (last_change, asset.made_public_at, asset.created_at) if time]
    return max(times).isoformat() if times else None


def get_public_search_data() -> PublicSearchData:
    """Everything public that herniarchiv.cz makes searchable.  It builds its search
    index from this, so nothing hidden from visitors may end up here."""
    public_assets = Asset.privacy.in_(PUBLIC_PRIVACIES)
    assets = db.session.scalars(
        select(Asset)
        .where(public_assets)
        .options(
            selectinload(Asset.tags),
            selectinload(Asset.companies),
            selectinload(Asset.platforms),
            selectinload(Asset.mediums),
        )
        .order_by(Asset.id)
    )
    # The list of tags is for staff only, so don't reveal those of hidden assets
    tags = db.session.scalars(
        select(AssetTag).where(AssetTag.assets.any(public_assets)).order_by(AssetTag.id)
    )
    image_paths = get_primary_image_paths()
    last_changes = get_last_changes()

    return {
        'assets': [
            {
                'id': asset.id,
                'slug': asset.slug,
                'name': asset.name,
                'name_cs': asset.name_cs or None,
                'name_en': asset.name_en or None,
                'code': asset.code_without_organization,
                'product_codes': asset.product_codes or [],
                'serial': asset.serial,
                'description': markdown_to_text(asset.description),
                'description_cs': markdown_to_text(asset.description_cs),
                'description_en': markdown_to_text(asset.description_en),
                'note': asset.note,
                'model': asset.model,
                'tags': [tag.name for tag in asset.tags],
                'companies': [company.name for company in asset.companies],
                'platforms': [platform.name for platform in asset.platforms],
                'mediums': [medium.name for medium in asset.mediums],
                'image': image_paths.get(asset.id),
                'updated_at': updated_at(asset, last_changes.get(asset.id)),
            }
            for asset in assets
        ],
        'tags': [
            {
                'id': tag.id,
                'name': tag.name,
                'description': tag.description,
                'url': tag.url,
                'list_path': url_for('asset.index_view', flt1_45=tag.name),
                'is_featured': tag.is_featured,
                'is_collection': tag.is_collection,
                'is_project': tag.is_project,
                'is_post': tag.is_post,
            }
            for tag in tags
        ],
    }
