"""Lead tag metadata and bounded, cursor-based filtering of CRM lead pages."""

from ats.adapters import Rejected
from ats.domain import Problem

CRM_PAGE_SIZE = 250
MAX_SCAN_PAGES = 5
MAX_CRM_PAGE = 10000
MAX_SELECTED_TAGS = 50


def read_tags(crm):
    tags = {}
    for page in range(1, 21):
        result = crm.read("/api/v4/leads/tags", {"limit": 250, "page": page})
        for raw in result.get("_embedded", {}).get("tags", []):
            ident = int(raw["id"])
            if ident > 0:
                tags[ident] = {"id": ident, "name": str(raw.get("name") or "")[:120]}
        if not result.get("_links", {}).get("next"):
            return sorted(tags.values(), key=lambda row: (row["name"].casefold(), row["id"]))
    raise Rejected("crm_tags_page_limit")


def require_tags(crm, tag_ids):
    params = {f"filter[id][{index}]": ident for index, ident in enumerate(tag_ids)}
    result = crm.read("/api/v4/leads/tags", {**params, "limit": len(tag_ids)})
    found = {str(row.get("id")) for row in result.get("_embedded", {}).get("tags", [])}
    if not {str(ident) for ident in tag_ids}.issubset(found):
        raise Problem(409, "tag_filter_changed")


def has_any_tag(lead, tag_ids):
    # Tags on the linked contact are deliberately not considered.
    return any(str(row.get("id")) in tag_ids
               for row in lead.get("_embedded", {}).get("tags") or [])


def read_cursor(cursor):
    if cursor is None:
        return 1, 0
    parts = cursor.split(":")
    if len(parts) != 2 or not all(part.isascii() and part.isdigit() for part in parts):
        raise Problem(422, "tag_cursor_invalid")
    page, offset = map(int, parts)
    if not 1 <= page <= MAX_CRM_PAGE or not 0 <= offset < CRM_PAGE_SIZE:
        raise Problem(422, "tag_cursor_invalid")
    return page, offset


def tagged_leads(crm, params, tag_ids, cursor, limit, matches):
    """Scan only own stage/status matches, returning a continuation for the rest.

    The public SDK lead filters do not expose a tag condition. Matching actual
    embedded tag IDs locally avoids relying on an undocumented provider filter.
    A bounded scan can return a short page; the cursor still advances safely.
    """
    page, offset = read_cursor(cursor)
    tag_ids = {str(ident) for ident in tag_ids}
    selected = []
    for _ in range(MAX_SCAN_PAGES):
        response = crm.read("/api/v4/leads", {**params, "page": page, "limit": CRM_PAGE_SIZE})
        rows = sorted(response.get("_embedded", {}).get("leads", []),
                      key=lambda row: int(row["id"]), reverse=True)
        has_more = bool(response.get("_links", {}).get("next"))
        for index in range(offset, len(rows)):
            row = rows[index]
            if matches(row) and has_any_tag(row, tag_ids):
                selected.append(row)
            if len(selected) == limit:
                if index + 1 < len(rows):
                    return selected, f"{page}:{index+1}"
                if not has_more:
                    return selected, None
                if page == MAX_CRM_PAGE:
                    raise Problem(409, "tag_scan_limit")
                return selected, f"{page+1}:0"
        if not has_more:
            return selected, None
        if page == MAX_CRM_PAGE:
            raise Problem(409, "tag_scan_limit")
        page, offset = page + 1, 0
    return selected, f"{page}:0"
