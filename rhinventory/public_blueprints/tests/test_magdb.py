from flask.testing import FlaskClient

from rhinventory.models.file import BackgroundColor, File, FileCategory, FileStore
from rhinventory.models.magdb import IssueStatus, Issuer, Magazine, MagazineIssue, \
    MagazineIssueVersion, MagazineIssueVersionFiles, MagDBFileType


def test_public_magdb_stats(client: FlaskClient, db_session):
    Magazine.get_or_create("Older Magazine")
    magazine, _ = Magazine.get_or_create("Newer Magazine")
    version = MagazineIssueVersion(magazine_issue=MagazineIssue(magazine=magazine))
    logo = File(filepath="newer_logo.svg", storage=FileStore.local, category=FileCategory.logo,
                background_color=BackgroundColor.dark)
    db_session.add(MagazineIssueVersionFiles(
        magazine_issue_version=version, file=logo, file_type=MagDBFileType.logo,
    ))
    db_session.commit()

    response = client.get("/public-magdb/stats.json")
    assert response.status_code == 200
    assert response.json["magazine_count"] == 2
    latest = response.json["latest_magazine"]
    assert latest["title"] == "Newer Magazine"
    assert latest["slug"] == "newer-magazine"
    assert latest["logo"]["url"].endswith("newer_logo.svg")
    assert latest["logo"]["background_color"] == "dark"


def test_public_magdb_catalog_summary(client: FlaskClient, db_session):
    magazine, _ = Magazine.get_or_create("Summed Magazine")
    Magazine.get_or_create("Empty Magazine")
    big, small = Issuer(title="Big Issuer"), Issuer(title="Small Issuer")

    def add_issue(number, year, issuer, statuses):
        issue = MagazineIssue(magazine=magazine, issue_number=number, published_year=year,
                              issuer=issuer)
        db_session.add(issue)
        for status in statuses:
            db_session.add(MagazineIssueVersion(magazine_issue=issue, status=status))

    add_issue(1, 1995, small, [IssueStatus.have])
    add_issue(2, 1996, big, [IssueStatus.dont_have, IssueStatus.have])
    add_issue(3, 1997, big, [IssueStatus.dont_have])
    add_issue(4, None, None, [IssueStatus.problems])
    # an issue without versions is not public, so the summary does not count it
    add_issue(5, 2010, small, [])
    db_session.commit()

    response = client.get("/public-magdb/catalog.json")
    assert response.status_code == 200
    magazines = {magazine["title"]: magazine for magazine in response.json["magazines"]}

    summed = magazines["Summed Magazine"]
    assert summed["first_year"] == 1995
    assert summed["last_year"] == 1997
    assert summed["issue_count"] == 4
    assert summed["have_count"] == 2
    assert summed["issuers"] == ["Big Issuer", "Small Issuer"]

    empty = magazines["Empty Magazine"]
    assert empty["first_year"] is None
    assert empty["last_year"] is None
    assert empty["issue_count"] == 0
    assert empty["have_count"] == 0
    assert empty["issuers"] == []
