"""Add name_cs and name_en to asset attributes

Revision ID: d29572590aeb
Revises: 716b8b5592d3
Create Date: 2026-12-12 09:54:19.135861

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd29572590aeb'
down_revision = '716b8b5592d3'
branch_labels = None
depends_on = None


TABLES = ['platforms', 'media', 'packagings', 'hardware_type']

# Translations for herniarchiv.cz of the names in use, as (name, name_cs, name_en).
# None keeps the name for that language.  Names not listed stay untranslated.
TRANSLATIONS: dict[str, list[tuple[str, str | None, str | None]]] = {
    'media': [
        ('Casette', 'Kazeta', 'Cassette'),
        ('Cartridge', 'Cartridge', None),
        ('Floppy 3"', 'Disketa 3″', '3″ floppy disk'),
        ('Floppy 3½', 'Disketa 3½″', '3½″ floppy disk'),
        ('Floppy 31⁄2', 'Disketa 3½″', '3½″ floppy disk'),
        ('Floppy 5¼', 'Disketa 5¼″', '5¼″ floppy disk'),
        ('Floppy 8"', 'Disketa 8″', '8″ floppy disk'),
        ('Tape reel', 'Cívka s páskem', None),
        ('Zip disk', 'Disk Zip', None),
        ('LP', 'Gramofonová deska (LP)', 'LP record'),
        ('Blu-Ray', 'Blu-ray', 'Blu-ray'),
        ('MiniCD', 'Mini CD', 'Mini CD'),
        ('MiniDVD', 'Mini DVD', 'Mini DVD'),
        ('Steam code', 'Kód pro Steam', None),
        ('Other', 'Jiné', None),
    ],
    'packagings': [
        ('Box', 'Krabice', None),
        ('Longbox', 'Dlouhá krabice (longbox)', None),
        ('Carton', 'Kartonová krabice', None),
        ('Case', 'Pouzdro', None),
        ('Jewel', 'Plastový obal na CD', 'Jewel case'),
        ('Sleeve', 'Papírový obal', None),
        ('Plastic Sleeve', 'Plastový obal', 'Plastic sleeve'),
        ('Long Sleeve', 'Dlouhý obal', 'Long sleeve'),
        ('A5 Sleeve', 'Obal A5', 'A5 sleeve'),
        ('Tall A5 sleeve', 'Vysoký obal A5', None),
        ('Slipcover', 'Přebal', None),
        ('Slipcase', 'Ochranné pouzdro', None),
        ('Envelope', 'Obálka', None),
        ('Book', 'Kniha', None),
    ],
    'hardware_type': [
        ('case', 'Skříň', 'Case'),
        ('mb', 'Základní deska', 'Motherboard'),
        ('cpu', 'Procesor', 'Processor'),
        ('ram', 'Operační paměť', 'Memory'),
        ('controller', 'Řadič', 'Controller'),
        ('sound', 'Zvuková karta', 'Sound card'),
        ('vga', 'Grafická karta', 'Graphics card'),
        ('hdd', 'Pevný disk', 'Hard disk drive'),
        ('fdd', 'Disketová mechanika', 'Floppy disk drive'),
        ('odd', 'Optická mechanika', 'Optical drive'),
        ('psu', 'Zdroj', 'Power supply'),
        ('nic', 'Síťová karta', 'Network card'),
        ('other', 'Jiné', 'Other'),
    ],
}


def upgrade():
    for table in TABLES:
        op.add_column(table, sa.Column('name_cs', sa.String(), nullable=True))
        op.add_column(table, sa.Column('name_en', sa.String(), nullable=True))

    for table, translations in TRANSLATIONS.items():
        t = sa.table(table, sa.column('name', sa.String), sa.column('name_cs', sa.String),
                     sa.column('name_en', sa.String))
        for name, name_cs, name_en in translations:
            op.execute(t.update().where(t.c.name == name).values(name_cs=name_cs, name_en=name_en))


def downgrade():
    for table in TABLES:
        op.drop_column(table, 'name_en')
        op.drop_column(table, 'name_cs')
