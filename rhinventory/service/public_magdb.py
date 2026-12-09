from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload, selectinload

from rhinventory.extensions import db
from rhinventory.models.magdb import (
    IssueStatus,
    Issuer,
    MagazineIssue,
    MagazineIssueVersion,
    MagazineIssueVersionFiles,
    MagazineSupplementVersion,
)


@dataclass
class MagazineSummary:
    """Numbers about the public issues of one magazine, for the catalog."""
    first_year: int | None = None
    last_year: int | None = None
    issue_count: int = 0
    # issues that have at least one version with the status "have"
    have_count: int = 0
    # the issuers, from the issuer of the most issues to the issuer of the fewest
    issuers: list[str] = field(default_factory=list)


def _is_public():
    # an issue without a single version is an incomplete record, keep it unpublished
    return MagazineIssue.versions.any()


class PublicMagDBService:
    def list_magazine(self, magazine_id: int) -> list[MagazineIssue]:
        """All issues of a magazine, in publication order, with everything the public
        templates render loaded up front.

        Which of the loaded fields actually end up public is decided by the templates
        rendering these, see magdb/magazine_detail.yaml.jinja2.
        """
        query = (
            select(MagazineIssue)
            .where(MagazineIssue.magazine_id == magazine_id, _is_public())
            .options(
                joinedload(MagazineIssue.issuer),
                selectinload(MagazineIssue.versions).options(
                    selectinload(MagazineIssueVersion.prices),
                    selectinload(MagazineIssueVersion.files)
                        .joinedload(MagazineIssueVersionFiles.file),
                    selectinload(MagazineIssueVersion.supplements)
                        .joinedload(MagazineSupplementVersion.magazine_supplement),
                ),
            )
            .order_by(
                MagazineIssue.published_year,
                MagazineIssue.published_month,
                MagazineIssue.published_day,
                MagazineIssue.issue_number,
            )
        )

        return list(db.session.scalars(query))

    def summarize_magazines(self) -> dict[int, MagazineSummary]:
        """A summary of the public issues of each magazine, by magazine ID.

        A magazine without public issues has no entry.
        """
        have = MagazineIssue.versions.any(MagazineIssueVersion.status == IssueStatus.have)
        counts = (
            select(
                MagazineIssue.magazine_id,
                func.min(MagazineIssue.published_year),
                func.max(MagazineIssue.published_year),
                func.count(),
                func.count().filter(have),
            )
            .where(_is_public())
            .group_by(MagazineIssue.magazine_id)
        )
        summaries = {
            magazine_id: MagazineSummary(first_year, last_year, issue_count, have_count)
            for magazine_id, first_year, last_year, issue_count, have_count
            in db.session.execute(counts)
        }

        issuers = (
            select(MagazineIssue.magazine_id, Issuer.title)
            .join(Issuer)
            .where(_is_public())
            .group_by(MagazineIssue.magazine_id, Issuer.id, Issuer.title)
            .order_by(MagazineIssue.magazine_id, func.count().desc(), Issuer.title)
        )
        for magazine_id, title in db.session.execute(issuers):
            summaries[magazine_id].issuers.append(title)

        return summaries
