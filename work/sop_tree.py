from urllib.parse import unquote, urlsplit

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils.text import slugify

from .company import work_records
from .company_models import Company
from .models import SOP

MAX_SOP_DEPTH = 3
RESERVED_SLUGS = {"new", "edit", "delete", "move"}


class SOPTreeError(ValueError):
    def __init__(self, message, *, field="parent", status=400):
        super().__init__(message)
        self.field = field
        self.status = status


def sop_records(user, company):
    return work_records(SOP, user, company).select_related("parent__parent")


def sop_lineage(sop):
    ancestors = []
    node = sop
    while node is not None:
        ancestors.append(node)
        node = node.parent
    return list(reversed(ancestors))


def sop_key(sop):
    return "/".join(node.slug for node in sop_lineage(sop))


def sop_url(sop):
    return reverse("sop-detail", kwargs={"sop_path": sop_key(sop)})


def sop_payload(sop):
    return {
        "slug": sop.slug,
        "path": sop_url(sop),
        "title": sop.title,
        "body": sop.body,
        "parent": sop.parent.slug if sop.parent else None,
    }


def _clean_path(value):
    if not isinstance(value, str) or not value:
        raise SOPTreeError("SOP not found.", status=404)
    try:
        path = unquote(urlsplit(value).path)
    except ValueError as error:
        raise SOPTreeError("SOP not found.", status=404) from error
    if path.startswith("/sops/"):
        path = path[len("/sops/"):]
    path = path.strip("/")
    parts = path.split("/")
    if len(parts) > MAX_SOP_DEPTH or any(not part or slugify(part) != part for part in parts):
        raise SOPTreeError("SOP not found.", status=404)
    return path, parts[-1]


def resolve_sop(user, company, slug_or_path, *, strict_path=False):
    key, slug = _clean_path(slug_or_path)
    sop = sop_records(user, company).filter(slug=slug).first()
    if sop is None or ((strict_path or "/" in key) and sop_key(sop) != key):
        raise SOPTreeError("SOP not found.", status=404)
    return sop


def _free_slug(title, used):
    base = slugify(title)[:180].strip("-_") or "page"
    slug = base
    counter = 2
    while slug in used or slug in RESERVED_SLUGS:
        suffix = f"-{counter}"
        slug = f"{base[:180 - len(suffix)]}{suffix}"
        counter += 1
    return slug


def _check_move(sop, parent, nodes):
    from collections import defaultdict

    children = defaultdict(list)
    for node in nodes:
        children[node.parent_id].append(node.pk)

    subtree_height = 1
    if sop is not None:
        pending = [(sop.pk, 1)]
        while pending:
            pk, height = pending.pop()
            if parent is not None and pk == parent.pk:
                raise SOPTreeError("A page cannot move under itself or one of its sub-pages.")
            subtree_height = max(subtree_height, height)
            pending.extend((child, height + 1) for child in children[pk])

    depth = len(sop_lineage(parent)) if parent else 0
    if depth + subtree_height > MAX_SOP_DEPTH:
        raise SOPTreeError("SOPs can be nested up to three levels.")


@transaction.atomic
def save_sop(user, company, data, *, sop=None):
    if company is None:
        get_user_model().objects.select_for_update().get(pk=user.pk)
    else:
        Company.objects.select_for_update().get(pk=company.pk)
    nodes = list(work_records(SOP, user, company).select_for_update().order_by("pk"))
    by_pk = {node.pk: node for node in nodes}
    if sop is not None:
        sop = by_pk.get(sop.pk)
        if sop is None:
            raise SOPTreeError("SOP not found.", status=404)

    title = data.get("title", sop.title if sop else "")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 180:
        raise SOPTreeError("Enter a title of 1–180 characters.", field="title")
    body = data.get("body", sop.body if sop else "")
    if not isinstance(body, str):
        raise SOPTreeError("Enter the SOP body as text.", field="body")

    for node in nodes:
        if node.parent_id:
            node.parent = by_pk[node.parent_id]
    parent = sop.parent if sop and sop.parent_id else None
    if "parent" in data:
        value = data["parent"]
        if value in ("", None):
            parent = None
        else:
            key, slug = _clean_path(value)
            parent = next((node for node in nodes if node.slug == slug), None)
            if parent is None or ("/" in key and sop_key(parent) != key):
                raise SOPTreeError("Parent page not found.")
    _check_move(sop, parent, nodes)

    if sop is None:
        return SOP.objects.create(
            owner=user, company=company, title=title.strip(), body=body, parent=parent,
            slug=_free_slug(title, {node.slug for node in nodes}),
        )
    sop.title = title.strip()
    sop.body = body
    sop.parent = parent
    sop.save(update_fields=["title", "body", "parent"])
    return sop


@transaction.atomic
def delete_sop(user, company, sop):
    record = work_records(SOP, user, company).select_for_update().filter(pk=sop.pk).first()
    if record is None:
        raise SOPTreeError("SOP not found.", status=404)
    if record.subpages.exists():
        raise SOPTreeError("Move the sub-pages before deleting this page.", status=409)
    record.delete()
