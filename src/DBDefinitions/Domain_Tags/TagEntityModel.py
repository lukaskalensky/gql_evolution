from typing import Optional
from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.DBDefinitions.BaseModel import BaseDBModel, UUIDFKey, IDType


class TagEntityModel(BaseDBModel):
    """Represents assignment of a specific tag to an entity."""
    __tablename__ = "tag_entities"
    # Tentýž vlastník smí tag k entitě přiřadit jen jednou, i při souběžných požadavcích.
    __table_args__ = (
        UniqueConstraint("owner_id", "entity_id", "tag_id", name="uq_tag_entities_owner_entity_tag"),
    )

    entity_id: Mapped[Optional[IDType]] = UUIDFKey(
        nullable=True,
        comment="identifikátor označené entity"
    )
    entity_type_id: Mapped[Optional[IDType]] = UUIDFKey(
        nullable=True,
        comment="typ označené entity"
    )
    tag_id: Mapped[Optional[IDType]] = mapped_column(
        ForeignKey("tags.id"),
        index=True,
        nullable=True,
        default=None,
        comment="identifikátor přiřazeného tagu"
    )
    owner_id: Mapped[Optional[IDType]] = UUIDFKey(
        ForeignKey("users.id"),
        nullable=True,
        default=None,
        comment="vlastník tohoto přiřazení"
    )

    tag = relationship(
        "TagModel",
        back_populates="tag_entities",
        uselist=False,
    )
