"""Renaming and deleting categories."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import cleaning
from app.models import Category, CategoryMap, CategoryRule, Transaction

RESERVED = {cleaning.UNCATEGORIZED.lower(), cleaning.EXCLUDE.lower()}


class CategoryError(ValueError):
    pass


def _find(session: Session, name: str) -> Category | None:
    return next((c for c in session.scalars(select(Category)) if c.name.lower() == name.strip().lower()), None)


def usage(session: Session) -> list[dict]:
    """Every category with its transaction and rule counts."""
    tx = dict(session.execute(
        select(Transaction.category, func.count()).where(Transaction.excluded.is_(False)).group_by(Transaction.category)
    ).all())
    rules = dict(session.execute(select(CategoryRule.category, func.count()).group_by(CategoryRule.category)).all())
    return [{"name": c.name, "transactions": tx.get(c.name, 0), "rules": rules.get(c.name, 0)}
            for c in sorted(session.scalars(select(Category)), key=lambda c: c.name.casefold())]


def _point_map_at(session: Session, old: str, new: str | None) -> None:
    for m in session.scalars(select(CategoryMap).where(CategoryMap.target == old)):
        m.target = new
    row = session.get(CategoryMap, old)
    if row is None:
        session.add(CategoryMap(source=old, target=new))
    else:
        row.target = new
    if new is not None:
        # The new name is a real category again: don't map it away.
        loop = session.get(CategoryMap, new)
        if loop is not None:
            session.delete(loop)


def rename(session: Session, old: str, new: str) -> dict:
    """Rename a category, or merge it into another when the new name exists."""
    cat = _find(session, old)
    new = new.strip()
    if cat is None:
        raise CategoryError("No such category.")
    if not new or len(new) > 50 or new.lower() in RESERVED:
        raise CategoryError("Pick a different name.")
    target = _find(session, new)
    if target is cat:
        if cat.name == new:
            return {"name": new, "merged": False, "changed": 0}
        target = None  # only the capitalisation changes
    old_name = cat.name
    if target is None:
        cat.name = new
        final = new
    else:
        session.delete(cat)
        final = target.name
    session.flush()
    for r in session.scalars(select(CategoryRule).where(CategoryRule.category == old_name)):
        r.category = final
    for t in session.scalars(select(Transaction).where(Transaction.manual_category == old_name)):
        t.manual_category = final
    _point_map_at(session, old_name, final)
    session.flush()
    changed = cleaning.reclassify(session)
    return {"name": final, "merged": target is not None, "changed": changed}


def delete(session: Session, name: str) -> dict:
    """Delete a category: its rules go, and its transactions become Uncategorized."""
    cat = _find(session, name)
    if cat is None:
        raise CategoryError("No such category.")
    old_name = cat.name
    rules = session.scalars(select(CategoryRule).where(CategoryRule.category == old_name)).all()
    for r in rules:
        session.delete(r)
    for t in session.scalars(select(Transaction).where(Transaction.manual_category == old_name)):
        t.manual_category = None
    session.delete(cat)
    _point_map_at(session, old_name, None)
    session.flush()
    changed = cleaning.reclassify(session)
    return {"deleted": old_name, "rules_removed": len(rules), "changed": changed}


def resolve(session: Session, category: str) -> str:
    """The stored spelling of a category name; creates it if new. Exclude is allowed."""
    category = category.strip()
    if not category or len(category) > 50 or category.lower() == cleaning.UNCATEGORIZED.lower():
        raise CategoryError("Pick a category (or Exclude).")
    if category.lower() == cleaning.EXCLUDE.lower():
        return cleaning.EXCLUDE
    existing = _find(session, category)
    if existing is not None:
        return existing.name
    session.add(Category(name=category, sort=100))
    created(session, category)
    return category


def created(session: Session, name: str) -> None:
    """A category was (re)created by hand: stop mapping that name away."""
    row = session.get(CategoryMap, name)
    if row is not None:
        session.delete(row)
