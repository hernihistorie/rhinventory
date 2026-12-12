"""The public data of one asset, from which herniarchiv.cz renders its page of the asset.

Everything here is what a visitor who is not logged in may see, also when the request
comes from a logged-in user.  Thus, privacy is checked here explicitly, not with
`visible_to_current_user()`.
"""
from datetime import datetime
from typing import NotRequired, TypedDict

from flask import current_app, url_for
from flask_admin.contrib.sqla.filters import FilterEqual
from sqlalchemy import Column, select

from rhinventory.extensions import db
from rhinventory.models.aggregates.statement import Statement
from rhinventory.models.asset import Asset, AssetCondition
from rhinventory.models.asset_attributes import AssetTag, Company, Medium, Packaging, Platform
from rhinventory.models.computers import HardwareType
from rhinventory.models.enums import PUBLIC_PRIVACIES
from rhinventory.models.file import File
from rhinventory.models.properties.properties import properties_by_id
from rhinventory.public_search import get_primary_image_paths, image_path


class PublicAttribute(TypedDict):
    id: int
    name: str
    list_path: str


class PublicTranslatedAttribute(PublicAttribute):
    """`name_cs` and `name_en` are None if not translated: show `name` then."""
    name_cs: str | None
    name_en: str | None


class PublicTag(PublicAttribute):
    description: str | None
    url: str | None
    link_title: str | None
    is_collection: bool
    is_project: bool
    is_post: bool


class PublicCategory(TypedDict):
    key: str
    list_path: str


class PublicOrganization(TypedDict):
    name: str
    shortname: str | None
    url: str | None
    icon_url: str | None


class PublicImage(TypedDict):
    id: int
    url: str
    thumbnail_url: str
    title: str | None
    size: int | None


class PublicFile(TypedDict):
    id: int
    filename: str
    url: str
    category: str | None
    size: int | None
    primary: bool
    title: str | None


class PublicStatement(TypedDict):
    property_id: str
    property: str
    value: str


class PublicFloppyDiskCapture(TypedDict):
    dumped_at: str | None
    operator_name: str | None
    drive_name: str | None
    converted: bool | None
    has_errors: bool | None
    error_count: int | None
    parsing_errors: int | None


class AssetCard(TypedDict):
    """A related asset, shown as a small card.  A hidden asset in a chain of parents or
    locations is only `{"hidden": True}`."""
    hidden: bool
    id: NotRequired[int]
    slug: NotRequired[str]
    name: NotRequired[str]
    code: NotRequired[str]
    category: NotRequired[str]
    image: NotRequired[str | None]


class PublicAsset(TypedDict):
    id: int
    slug: str
    name: str
    name_cs: str | None
    name_en: str | None
    code: str
    category_exposes_number: bool
    category: PublicCategory
    organization: PublicOrganization | None
    description: str | None
    description_cs: str | None
    description_en: str | None
    note: str | None
    model: str | None
    serial: str | None
    product_codes: list[str]
    condition: str | None
    made_public_at: str | None
    companies: list[PublicAttribute]
    platforms: list[PublicTranslatedAttribute]
    mediums: list[PublicTranslatedAttribute]
    packaging: list[PublicTranslatedAttribute]
    hardware_type: PublicTranslatedAttribute | None
    tags: list[PublicTag]
    images: list[PublicImage]
    files: list[PublicFile]
    statements: list[PublicStatement]
    parents: list[AssetCard]
    children: list[AssetCard]
    hidden_children: int
    locations: list[AssetCard]
    contents: list[AssetCard]
    hidden_contents: int
    floppy_disk_captures: list[PublicFloppyDiskCapture]


def is_public(obj: Asset | File) -> bool:
    return obj.privacy in PUBLIC_PRIVACIES


def isoformat(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def asset_list_path(column: Column, value: str) -> str:
    """Path of the asset list, filtered to the assets whose `column` equals `value`.

    The list addresses its filters by their position (e.g. `flt1_47`), so the position
    is looked up in the asset view instead of written here.
    """
    admin = current_app.extensions['admin'][0]
    view = next(view for view in admin._views if view.endpoint == 'asset')
    for arg, (_, flt) in view._filter_args.items():
        if isinstance(flt, FilterEqual) and flt.column is column:
            return url_for('asset.index_view', **{f'flt1_{arg}': value})
    raise LookupError(f"The asset list has no equality filter for {column}")


def attribute(obj: Company | AssetTag) -> PublicAttribute:
    return {
        'id': obj.id,
        'name': obj.name,
        'list_path': asset_list_path(type(obj).__table__.c.name, obj.name),
    }


def translated_attribute(obj: Platform | Medium | Packaging | HardwareType) -> PublicTranslatedAttribute:
    return {
        'id': obj.id,
        'name': obj.name,
        'name_cs': obj.name_cs or None,
        'name_en': obj.name_en or None,
        'list_path': asset_list_path(type(obj).__table__.c.name, obj.name),
    }


def tag(obj: AssetTag) -> PublicTag:
    return {
        **attribute(obj),
        'description': obj.description,
        'url': obj.url,
        'link_title': obj.link_title,
        'is_collection': obj.is_collection,
        'is_project': obj.is_project,
        'is_post': obj.is_post,
    }


def get_images_and_files(asset: Asset) -> tuple[list[PublicImage], list[PublicFile]]:
    """The public files of the asset: the images that browsers can show, and the
    other files.  The order is the same as on rhinventory's page, primary first."""
    images: list[PublicImage] = []
    files: list[PublicFile] = []
    for file in asset._sorted_files:
        if not is_public(file):
            continue
        thumbnail_url = file.is_image and image_path(file.id, file.filepath, file.has_thumbnail)
        if thumbnail_url:
            images.append({
                'id': file.id,
                'url': file.url,
                'thumbnail_url': thumbnail_url,
                'title': file.title,
                'size': file.size,
            })
        else:
            files.append({
                'id': file.id,
                'filename': file.filename,
                'url': file.url,
                'category': file.category.name if file.category else None,
                'size': file.size,
                'primary': file.primary,
                'title': file.title,
            })
    return images, files


def get_statements(asset: Asset) -> list[PublicStatement]:
    """Statements about the asset with a known property, such as links to other sites."""
    statements = db.session.scalars(
        select(Statement)
        .where(Statement.subject_id == asset.id, Statement.deleted_at.is_(None))
        .order_by(Statement.id)
    )
    return [
        {
            'property_id': str(statement.property_id),
            'property': properties_by_id[statement.property_id].name,
            'value': statement.value,
        }
        for statement in statements
        if statement.property_id in properties_by_id and statement.value
    ]


def cards(assets: list[Asset]) -> list[AssetCard]:
    """Cards of related assets.  Hidden assets become placeholders."""
    images = get_primary_image_paths([asset.id for asset in assets if is_public(asset)])
    return [
        {
            'hidden': False,
            'id': asset.id,
            'slug': asset.slug,
            'name': asset.name,
            'code': asset.code_without_organization,
            'category': asset.category.name,
            'image': images.get(asset.id),
        }
        if is_public(asset) else {'hidden': True}
        for asset in assets
    ]


def get_public_asset(asset: Asset) -> PublicAsset:
    """The public data of an asset that is public."""
    assert is_public(asset)
    images, files = get_images_and_files(asset)
    children = [child for child in asset.children or [] if is_public(child)]
    contents = [content for content in asset.contains or [] if is_public(content)]
    organization = asset.organization

    return {
        'id': asset.id,
        'slug': asset.slug,
        'name': asset.name,
        'name_cs': asset.name_cs or None,
        'name_en': asset.name_en or None,
        'code': asset.code_without_organization,
        'category_exposes_number': asset.CATEGORY_EXPOSE_NUMBER,
        'category': {
            'key': asset.category.name,
            'list_path': asset_list_path(Asset.__table__.c.category, asset.category.name),
        },
        'organization': organization and {
            'name': organization.name,
            'shortname': organization.shortname,
            'url': organization.url,
            'icon_url': organization.icon_url,
        },
        'description': asset.description or None,
        'description_cs': asset.description_cs or None,
        'description_en': asset.description_en or None,
        'note': asset.note or None,
        'model': asset.model or None,
        'serial': asset.serial or None,
        'product_codes': asset.product_codes or [],
        'condition': None if asset.condition_new == AssetCondition.unknown else asset.condition_new.name,
        'made_public_at': isoformat(asset.made_public_at),
        'companies': [attribute(company) for company in asset.companies or []],
        'platforms': [translated_attribute(platform) for platform in asset.platforms or []],
        'mediums': [translated_attribute(medium) for medium in asset.mediums or []],
        'packaging': [translated_attribute(packaging) for packaging in asset.packaging or []],
        'hardware_type': translated_attribute(asset.hardware_type) if asset.hardware_type and asset.hardware_type.name else None,
        'tags': [tag(asset_tag) for asset_tag in asset.tags or []],
        'images': images,
        'files': files,
        'statements': get_statements(asset),
        'parents': cards(asset.parents),
        'children': cards(children),
        'hidden_children': len(asset.children or []) - len(children),
        'locations': cards(asset.locations),
        'contents': cards(contents),
        'hidden_contents': len(asset.contains or []) - len(contents),
        'floppy_disk_captures': [
            {
                'dumped_at': isoformat(capture.dumped_at),
                'operator_name': capture.operator_name,
                'drive_name': capture.drive_name,
                'converted': capture.converted,
                'has_errors': capture.has_errors,
                'error_count': capture.error_count,
                'parsing_errors': capture.parsing_errors,
            }
            for capture in sorted(
                asset.floppy_disk_captures or [],
                key=lambda capture: capture.dumped_at or datetime.min,
            )
        ],
    }
