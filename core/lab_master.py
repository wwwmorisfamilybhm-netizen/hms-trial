"""Object-oriented Clinical Lab Master backend.

Provides cohesive domain classes for laboratory test grouping, parameter
management, catalogue querying/filtering, Excel export, and the Django
class-based view that powers the Split Master-Detail workspace.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
import re
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import ProtectedError, RestrictedError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View

from patients.models import ServiceDefinition, ServiceDepartment
from .operations import designation, is_admin


class LabGroupCatalog:
    """Manages standard and custom laboratory test groups, counts, and bucketing."""

    STANDARD_GROUPS = (
        "Haematology",
        "Biochemistry",
        "Microbiology",
        "Serology & Immunology",
        "Clinical Pathology",
        "Histopathology & Cytology",
        "Endocrinology",
        "Molecular Biology",
        "Other",
    )
    UNGROUPED_KEY = "__ungrouped__"
    UNGROUPED_LABEL = "Ungrouped"

    @classmethod
    def all_groups(cls, definitions) -> list[str]:
        """Return standard groups plus any custom group names present on definitions."""
        groups = list(cls.STANDARD_GROUPS)
        for definition in definitions:
            grp = cls.group_of(definition)
            if grp and grp not in groups:
                groups.append(grp)
        return groups

    @staticmethod
    def group_of(definition: ServiceDefinition) -> str:
        return str((definition.lab_template or {}).get("group") or "").strip()

    @classmethod
    def count_by_group(cls, definitions) -> tuple[dict[str, int], int]:
        """Return (counts_by_group, ungrouped_count) for a collection of tests."""
        counts: dict[str, int] = {}
        ungrouped = 0
        for definition in definitions:
            grp = cls.group_of(definition)
            if grp:
                counts[grp] = counts.get(grp, 0) + 1
            else:
                ungrouped += 1
        return counts, ungrouped

    @classmethod
    def build_pills(
        cls,
        query: "LabCatalogueQuery",
        ordered_groups: list[str],
        counts: dict[str, int],
        ungrouped_count: int,
        total_count: int,
    ) -> list[dict]:
        """Build clickable group rail/pill items with counts and URLs."""
        pills = [
            {
                "key": "",
                "label": "All tests",
                "count": total_count,
                "url": query.url(group=None),
            }
        ]
        for grp in ordered_groups:
            cnt = counts.get(grp, 0)
            if cnt or grp == query.group:
                pills.append({
                    "key": grp,
                    "label": grp,
                    "count": cnt,
                    "url": query.url(group=grp),
                })
        if ungrouped_count or query.group == cls.UNGROUPED_KEY:
            pills.append({
                "key": cls.UNGROUPED_KEY,
                "label": cls.UNGROUPED_LABEL,
                "count": ungrouped_count,
                "url": query.url(group=cls.UNGROUPED_KEY),
            })
        return pills

    @classmethod
    def bucket_rows(cls, rows: list[dict], ordered_groups: list[str], group_by: bool) -> list[dict]:
        """Group row dicts into ordered sections when group_by is enabled."""
        if not rows:
            return []
        if not group_by:
            return [{"name": "", "rows": rows, "count": len(rows)}]
        buckets: dict[str, list[dict]] = {}
        for row in rows:
            key = row["group"] or cls.UNGROUPED_LABEL
            buckets.setdefault(key, []).append(row)
        ordered_names = [grp for grp in ordered_groups if grp in buckets]
        if cls.UNGROUPED_LABEL in buckets:
            ordered_names.append(cls.UNGROUPED_LABEL)
        return [
            {"name": name, "rows": buckets[name], "count": len(buckets[name])}
            for name in ordered_names
        ]


class LabParameterManager:
    """Encapsulates report parameter (sub_tests) CRUD on a ServiceDefinition."""

    FIELDS = ("name", "code", "unit", "reference_value", "abnormal_low", "abnormal_high")

    @classmethod
    def list_for(cls, definition: ServiceDefinition) -> list[dict]:
        """Return ordered report parameters stored on a laboratory test."""
        rows = []
        stored = (definition.lab_template or {}).get("sub_tests") or []
        for index, item in enumerate(stored):
            if not isinstance(item, dict):
                continue
            rows.append({
                "id": item.get("id") or index + 1,
                **{field: str(item.get(field) or "") for field in cls.FIELDS},
            })
        return rows

    @classmethod
    def from_post(cls, request) -> list[dict]:
        """Rebuild the ordered parameter list from the editable sub-test table."""
        posted = {field: request.POST.getlist(f"sub_{field}") for field in ("id",) + cls.FIELDS}
        rows = []
        for index, raw_name in enumerate(posted["name"]):
            name = raw_name.strip()
            if not name:
                continue

            def value(field: str, position: int = index) -> str:
                values = posted[field]
                return values[position].strip() if position < len(values) else ""

            raw_id = value("id")
            rows.append({
                "id": int(raw_id) if raw_id.isdigit() else 0,
                "name": name,
                **{field: value(field) for field in cls.FIELDS if field != "name"},
            })
        next_id = max([row["id"] for row in rows] + [0]) + 1
        for row in rows:
            if not row["id"]:
                row["id"] = next_id
                next_id += 1
        return rows

    @staticmethod
    def resolve_index(request, items: list[dict]) -> int:
        """Resolve the posted sub-test row by stable id, falling back to list index."""
        raw_id = request.POST.get("sub_id", "")
        if raw_id.isdigit():
            for position, item in enumerate(items):
                if item["id"] == int(raw_id):
                    return position
        try:
            return int(request.POST.get("sub_index", ""))
        except (TypeError, ValueError):
            raise ValidationError("Select a sub test first.")

    @classmethod
    def apply_action(cls, request, definition: ServiceDefinition, action: str) -> tuple[list[dict], str]:
        """Execute a sub-test mutation (add, update, save, delete, move) and persist."""
        items = cls.list_for(definition)
        if action == "lab_subtest_add":
            name = request.POST.get("sub_new_name", "").strip()
            if not name:
                raise ValidationError("Enter the sub test name.")
            if any(item["name"].casefold() == name.casefold() for item in items):
                raise ValidationError(f"“{name}” is already a sub test of {definition.name}.")
            items.append({
                "id": max([item["id"] for item in items] + [0]) + 1,
                "name": name,
                **{
                    field: request.POST.get(f"sub_new_{field}", "").strip()
                    for field in cls.FIELDS if field != "name"
                },
            })
            note = f"Added sub test “{name}”."
        elif action == "lab_subtest_update":
            index = cls.resolve_index(request, items)
            if not 0 <= index < len(items):
                raise ValidationError("That sub test no longer exists. Refresh the page.")
            name = request.POST.get("sub_name", "").strip()
            if not name:
                raise ValidationError("Enter the sub test name.")
            if any(
                item["name"].casefold() == name.casefold()
                for position, item in enumerate(items) if position != index
            ):
                raise ValidationError(f"“{name}” is already a sub test of {definition.name}.")
            items[index] = {
                "id": items[index]["id"],
                "name": name,
                **{
                    field: request.POST.get(f"sub_{field}", "").strip()
                    for field in cls.FIELDS if field != "name"
                },
            }
            note = f"Saved “{name}”."
        elif action == "lab_subtest_save":
            items = cls.from_post(request)
            note = "Sub tests saved."
        else:
            index = cls.resolve_index(request, items)
            if not 0 <= index < len(items):
                raise ValidationError("That sub test no longer exists. Refresh the page.")
            if action == "lab_subtest_delete":
                note = f"Deleted sub test “{items.pop(index)['name']}”."
            else:
                target = index - 1 if request.POST.get("sub_direction") == "up" else index + 1
                if 0 <= target < len(items):
                    items[index], items[target] = items[target], items[index]
                note = "Sub test order updated."

        definition.lab_template = {**(definition.lab_template or {}), "sub_tests": items}
        definition.save(update_fields=["lab_template"])
        return items, note


class LabTestFormParser:
    """Parses, validates, and persists the Lab Master test create/edit form."""

    @classmethod
    def parse(cls, request) -> tuple[str, Decimal, dict]:
        name = request.POST.get("lab_name", "").strip()
        if not name:
            raise ValidationError("Test name is required.")
        try:
            price = Decimal(request.POST.get("lab_price", "0").strip() or "0")
            gst_rate = Decimal(request.POST.get("lab_gst_rate", "0").strip() or "0")
        except InvalidOperation:
            raise ValidationError("Enter a valid bill amount and GST rate.")
        if price < 0:
            raise ValidationError("Bill amount cannot be negative.")
        if gst_rate < 0 or gst_rate > 100:
            raise ValidationError("GST rate must be between 0 and 100 percent.")

        def turnaround_integer(field: str) -> int:
            value = request.POST.get(field, "0").strip()
            if not value:
                return 0
            if not value.isdigit():
                raise ValidationError("Turnaround time must use whole numbers.")
            return int(value)

        lab_template = {
            "enabled": request.POST.get("lab_enabled") == "on",
            "is_package": request.POST.get("lab_is_package") == "on",
            "code": request.POST.get("lab_code", "").strip(),
            "group": request.POST.get("lab_group", "").strip(),
            "reference_value": request.POST.get("lab_reference_value", "").strip(),
            "unit": request.POST.get("lab_unit", "").strip(),
            "abnormal_low": request.POST.get("lab_abnormal_low", "").strip(),
            "abnormal_high": request.POST.get("lab_abnormal_high", "").strip(),
            "pre_values": request.POST.get("lab_pre_values", "").strip(),
            "low_value_alert": request.POST.get("lab_low_value_alert", "").strip(),
            "high_value_alert": request.POST.get("lab_high_value_alert", "").strip(),
            "methodology": request.POST.get("lab_methodology", "").strip(),
            "instrument": request.POST.get("lab_instrument", "").strip(),
            "specimen": request.POST.get("lab_specimen", "").strip(),
            "report_type": request.POST.get("lab_report_type", "Normal Print-out").strip(),
            "outside_amount": request.POST.get("lab_outside_amount", "").strip(),
            "turnaround": {
                "days": turnaround_integer("lab_turnaround_days"),
                "hours": turnaround_integer("lab_turnaround_hours"),
                "minutes": turnaround_integer("lab_turnaround_minutes"),
            },
            "billable": request.POST.get("lab_billable") == "on",
            "hospital_expense": request.POST.get("lab_hospital_expense", "").strip(),
            "gst_rate": str(gst_rate),
            "tax_excluded": request.POST.get("lab_tax_excluded") == "on",
            "confidential": request.POST.get("lab_confidential") == "on",
        }
        return name, price, lab_template

    @classmethod
    def save(cls, request, lab_department: ServiceDepartment) -> ServiceDefinition:
        """Create or update a laboratory test, preserving existing sub_tests."""
        edit_pk = request.POST.get("lab_edit", "")
        definition = (
            ServiceDefinition.objects.filter(pk=edit_pk, department=lab_department).first()
            if edit_pk.isdigit()
            else None
        )
        name, price, lab_template = cls.parse(request)
        if ServiceDefinition.objects.filter(name__iexact=name).exclude(pk=definition.pk if definition else None).exists():
            raise ValidationError("A service with this test name already exists.")
        if definition:
            definition.name = name
            definition.price = price
            definition.is_active = lab_template["enabled"]
            definition.lab_template = {**(definition.lab_template or {}), **lab_template}
            definition.save()
        else:
            definition = ServiceDefinition.objects.create(
                name=name,
                department=lab_department,
                price=price,
                is_active=lab_template["enabled"],
                lab_template=lab_template,
            )
        return definition


@dataclass(frozen=True)
class LabCatalogueQuery:
    """Encapsulates Lab Master search, filter, sort, and URL generation."""

    SORTS = ("name", "-name", "price", "-price", "params", "-params")
    SORT_KEYS = {
        "name": lambda row: row["definition"].name.casefold(),
        "price": lambda row: row["definition"].price,
        "params": lambda row: len(row["subtests"]),
    }

    q: str = ""
    subs: bool = False
    status: str = "all"
    group: str = ""
    group_by: bool = False
    sort: str = "name"

    @classmethod
    def from_request(cls, request) -> "LabCatalogueQuery":
        q = (request.POST.get("q") or request.GET.get("q") or "").strip()
        subs = (request.POST.get("subs") or request.GET.get("subs")) == "1"
        status = (request.POST.get("status") or request.GET.get("status") or "all").strip()
        if status not in ("active", "inactive", "packages"):
            status = "all"
        group = (request.POST.get("group") or request.GET.get("group") or "").strip()
        group_by = (request.POST.get("group_by") or request.GET.get("group_by")) == "group"
        sort = request.GET.get("sort", "name")
        if sort not in cls.SORTS:
            sort = "name"
        return cls(q=q, subs=subs, status=status, group=group, group_by=group_by, sort=sort)

    def params(self, **overrides) -> dict:
        data: dict = {}
        if self.q:
            data["q"] = self.q
        if self.subs:
            data["subs"] = "1"
        if self.status != "all":
            data["status"] = self.status
        if self.group:
            data["group"] = self.group
        if self.group_by:
            data["group_by"] = "group"
        if self.sort != "name":
            data["sort"] = self.sort
        for key, value in overrides.items():
            if value in (None, "", "all", "name", False):
                data.pop(key, None)
            else:
                data[key] = value
        return data

    def url(self, **overrides) -> str:
        return self.build_url(self.params(**overrides))

    @staticmethod
    def build_url(params: dict) -> str:
        query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
        return f"{reverse('lab_master')}?{query}" if query else reverse("lab_master")

    @staticmethod
    def name_key(value) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

    @classmethod
    def detect_duplicates(cls, definitions: list[ServiceDefinition]) -> dict[int, list[str]]:
        keys = {
            d.pk: (cls.name_key(d.name), cls.name_key((d.lab_template or {}).get("code")))
            for d in definitions
        }
        found: dict[int, list[str]] = {d.pk: [] for d in definitions}
        for first in definitions:
            first_name, first_code = keys[first.pk]
            if not first_name:
                continue
            for second in definitions:
                if second.pk == first.pk:
                    continue
                second_name, second_code = keys[second.pk]
                if not second_name:
                    continue
                nested = min(len(first_name), len(second_name)) >= 3 and (
                    first_name in second_name or second_name in first_name
                )
                if first_name == second_name or nested or (first_code and first_code == second_code):
                    found[first.pk].append(second.name)
        return found

    def matches_status(self, definition: ServiceDefinition) -> bool:
        template = definition.lab_template or {}
        if self.status == "active":
            return definition.is_active
        if self.status == "inactive":
            return not definition.is_active
        if self.status == "packages":
            return bool(template.get("is_package"))
        return True

    def matches_group(self, definition: ServiceDefinition) -> bool:
        grp = LabGroupCatalog.group_of(definition)
        if self.group == LabGroupCatalog.UNGROUPED_KEY:
            return not grp
        if self.group:
            return grp == self.group
        return True

    def matches_search(self, definition: ServiceDefinition) -> bool:
        if not self.q:
            return True
        term = self.q.casefold()
        template = definition.lab_template or {}
        if (
            term in definition.name.casefold()
            or term in str(template.get("code") or "").casefold()
            or term in str(template.get("group") or "").casefold()
        ):
            return True
        if self.subs:
            return any(
                term in sub["name"].casefold() or term in sub["code"].casefold()
                for sub in LabParameterManager.list_for(definition)
            )
        return False

    def sort_rows(self, rows: list[dict]) -> list[dict]:
        rows.sort(
            key=self.SORT_KEYS[self.sort.lstrip("-")],
            reverse=self.sort.startswith("-"),
        )
        return rows

    @staticmethod
    def detail_facts(definition: ServiceDefinition) -> tuple[list[tuple[str, str]], int]:
        template = definition.lab_template or {}
        turnaround = template.get("turnaround") or {}
        parts = [
            f"{int(turnaround.get(part) or 0)}{suffix}"
            for part, suffix in (("days", "d"), ("hours", "h"), ("minutes", "m"))
            if turnaround.get(part)
        ]
        abnormal = " – ".join(
            value for value in (template.get("abnormal_low"), template.get("abnormal_high")) if value
        )
        alerts = " · ".join(
            f"{label} {value}"
            for label, value in (("Low", template.get("low_value_alert")), ("High", template.get("high_value_alert")))
            if value
        )
        billing = "Billable" if template.get("billable") else "Non-billable"
        if template.get("tax_excluded"):
            billing += " · Tax excluded"
        candidates = [
            ("Group", template.get("group")),
            ("Specimen", template.get("specimen")),
            ("Methodology", template.get("methodology")),
            ("Instrument", template.get("instrument")),
            ("Report type", template.get("report_type")),
            ("Unit", template.get("unit")),
            ("Reference value", template.get("reference_value")),
            ("Abnormal range", abnormal),
            ("Critical alerts", alerts),
            ("Turnaround", " ".join(parts)),
            ("GST rate", f"{template.get('gst_rate') or 0}%"),
            ("Billing", billing),
            ("Outside amount", f"₹{template['outside_amount']}" if template.get("outside_amount") else ""),
            ("Hospital expense", f"₹{template['hospital_expense']}" if template.get("hospital_expense") else ""),
            ("Pre values", template.get("pre_values")),
        ]
        facts = [(label, str(value)) for label, value in candidates if str(value or "").strip()]
        return facts, len(candidates) - len(facts)


class LabTestExporter:
    """Exports the filtered Lab Master catalogue and parameters to Excel."""

    @staticmethod
    def to_xlsx_response(test_rows: list[dict]) -> HttpResponse:
        from openpyxl import Workbook

        workbook = Workbook()
        master = workbook.active
        master.title = "Test Master"
        master.append(["Test ID", "Sl No", "Test Name", "Group", "Department", "Code", "Rate", "Active"])
        parameters = workbook.create_sheet("Sub Tests")
        parameters.append([
            "Test ID", "Test Name", "Sl No", "Sub Test Name", "Test Code", "Unit",
            "Reference", "Abnormal Low", "Abnormal High",
        ])
        for number, row in enumerate(test_rows, start=1):
            definition = row["definition"]
            master.append([
                definition.pk, number, definition.name, row.get("group", ""),
                definition.department.name, row["code"], float(definition.price),
                "Yes" if definition.is_active else "No",
            ])
            for sub_number, sub in enumerate(row["subtests"], start=1):
                parameters.append([
                    definition.pk, definition.name, sub_number, sub["name"], sub["code"],
                    sub["unit"], sub["reference_value"], sub["abnormal_low"], sub["abnormal_high"],
                ])
        for sheet in (master, parameters):
            for column in sheet.columns:
                width = max(len(str(cell.value or "")) for cell in column) + 2
                sheet.column_dimensions[column[0].column_letter].width = min(max(width, 8), 42)
        stream = BytesIO()
        workbook.save(stream)
        response = HttpResponse(
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="lab-master-{timezone.localdate():%Y%m%d}.xlsx"'
        return response


class LabMasterView(LoginRequiredMixin, View):
    """Class-based controller for Clinical Lab Master (Split Master-Detail UI)."""

    login_url = "login"
    template_name = "core/lab_master.html"
    form_template_name = "core/_lab_test_form.html"
    rows_template_name = "core/_lab_subtest_rows.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not is_admin(request.user) and designation(request.user) != "service_staff":
            raise PermissionDenied
        self.lab_department = ServiceDepartment.objects.filter(slug="laboratory").first()
        if not self.lab_department:
            raise ValidationError("Create the Laboratory service department before using Clinical Lab Master.")
        return super().dispatch(request, *args, **kwargs)

    # ── GET: workspace, form partial, or Excel export ───────────────────────

    def get(self, request):
        query = LabCatalogueQuery.from_request(request)
        all_tests = list(
            ServiceDefinition.objects.filter(department=self.lab_department)
            .select_related("department")
            .order_by("name")
        )
        lab_groups = LabGroupCatalog.all_groups(all_tests)
        duplicates = LabCatalogueQuery.detect_duplicates(all_tests)

        pre_group = [
            d for d in all_tests
            if query.matches_status(d) and query.matches_search(d)
        ]
        group_counts, ungrouped_count = LabGroupCatalog.count_by_group(pre_group)

        test_rows = [
            {
                "definition": d,
                "code": (d.lab_template or {}).get("code", ""),
                "group": LabGroupCatalog.group_of(d),
                "subtests": LabParameterManager.list_for(d),
                "duplicates": duplicates.get(d.pk, []),
                "url": query.url(test=d.pk),
                "edit_url": query.url(test=d.pk, lab_edit=d.pk),
            }
            for d in pre_group
            if query.matches_group(d)
        ]
        query.sort_rows(test_rows)

        if request.GET.get("export") == "xlsx":
            return LabTestExporter.to_xlsx_response(test_rows)

        lab_edit = (
            ServiceDefinition.objects.filter(pk=request.GET.get("lab_edit"), department=self.lab_department).first()
            if request.GET.get("lab_edit", "").isdigit()
            else None
        )
        test_param = request.GET.get("test", "")
        selected = next((d for d in all_tests if d.pk == int(test_param)), None) if test_param.isdigit() else None
        if selected is None and lab_edit is not None:
            selected = lab_edit

        close_form_url = query.url(test=selected.pk if selected else None)
        default_group = query.group if query.group and query.group != LabGroupCatalog.UNGROUPED_KEY else ""

        if request.GET.get("partial") == "form":
            return render(request, self.form_template_name, {
                "lab_department": self.lab_department,
                "lab_edit": lab_edit,
                "lab_groups": lab_groups,
                "default_group": default_group,
                "lab_only": True,
                "close_form_url": close_form_url,
            })

        grouped_sections = LabGroupCatalog.bucket_rows(test_rows, lab_groups, query.group_by)
        lab_counts = {
            "total": len(all_tests),
            "active": sum(1 for d in all_tests if d.is_active),
            "inactive": sum(1 for d in all_tests if not d.is_active),
            "packages": sum(1 for d in all_tests if (d.lab_template or {}).get("is_package")),
            "parameters": sum(len(LabParameterManager.list_for(d)) for d in all_tests),
            "duplicates": sum(1 for names in duplicates.values() if names),
        }
        facts, facts_missing = LabCatalogueQuery.detail_facts(selected) if selected else ([], 0)
        saved_param = request.GET.get("saved", "")

        return render(request, self.template_name, {
            "page_title": "Clinical Lab Master",
            "lab_department": self.lab_department,
            "lab_edit": lab_edit,
            "lab_groups": lab_groups,
            "default_group": default_group,
            "lab_only": True,
            "test_rows": test_rows,
            "grouped_sections": grouped_sections,
            "group_pills": LabGroupCatalog.build_pills(
                query, lab_groups, group_counts, ungrouped_count, len(pre_group)
            ),
            "view_modes": [
                {"key": "flat", "label": "Flat list", "active": not query.group_by, "url": query.url(group_by=None)},
                {"key": "group", "label": "Grouped", "active": query.group_by, "url": query.url(group_by="group")},
            ],
            "selected": selected,
            "subtests": LabParameterManager.list_for(selected) if selected else [],
            "search_q": query.q,
            "include_subtests": query.subs,
            "status_filter": query.status,
            "group_filter": query.group,
            "group_by": query.group_by,
            "sort": query.sort,
            "lab_counts": lab_counts,
            "facts": facts,
            "facts_missing": facts_missing,
            "saved_pk": int(saved_param) if saved_param.isdigit() else None,
            "show_test_form": bool(lab_edit or request.GET.get("lab_new") == "1"),
            "catalogue_url": query.url(),
            "close_form_url": close_form_url,
            "export_url": query.url(export="xlsx"),
            "new_test_url": query.url(lab_new="1"),
            "edit_test_url": query.url(test=selected.pk, lab_edit=selected.pk) if selected else "",
            "status_tabs": [
                {"key": key, "label": label, "count": lab_counts[count_key], "url": query.url(status=key)}
                for key, label, count_key in (
                    ("all", "All", "total"),
                    ("active", "Active", "active"),
                    ("inactive", "Disabled", "inactive"),
                    ("packages", "Packages", "packages"),
                )
            ],
            "sort_options": [
                {"key": key, "label": label, "url": query.url(sort=key)}
                for key, label in (
                    ("name", "Name A–Z"),
                    ("-name", "Name Z–A"),
                    ("price", "Rate low–high"),
                    ("-price", "Rate high–low"),
                    ("params", "Fewest parameters"),
                    ("-params", "Most parameters"),
                )
            ],
            "test_options": [
                {
                    "pk": d.pk,
                    "label": f"{d.name} · {(d.lab_template or {}).get('code')}" if (d.lab_template or {}).get("code") else d.name,
                    "url": query.url(test=d.pk),
                }
                for d in all_tests
            ],
        })

    # ── POST: action dispatch ───────────────────────────────────────────────

    def post(self, request):
        query = LabCatalogueQuery.from_request(request)
        try:
            payload = self._dispatch_action(request, query)
        except ValidationError as exc:
            edit = request.POST.get("lab_edit", "")
            test_pk = request.POST.get("lab_test", "")
            if request.POST.get("action") == "lab_save":
                fallback = query.url(lab_edit=edit) if edit.isdigit() else query.url(lab_new="1")
            else:
                fallback = query.url(test=test_pk if test_pk.isdigit() else None)
            return self._respond(request, {"ok": False, "error": " ".join(exc.messages), "redirect": fallback}, status=400)
        return self._respond(request, payload)

    def _dispatch_action(self, request, query: LabCatalogueQuery) -> dict:
        action = request.POST.get("action", "")
        handlers = {
            "lab_save": self._handle_save,
            "lab_toggle": self._handle_toggle,
            "lab_delete": self._handle_delete,
            "lab_bulk": self._handle_bulk,
            "lab_set_group": self._handle_set_group,
        }
        if action in handlers:
            return handlers[action](request, query)
        if action in ("lab_subtest_add", "lab_subtest_save", "lab_subtest_update", "lab_subtest_delete", "lab_subtest_move"):
            return self._handle_subtest(request, query, action)
        raise PermissionDenied

    def _get_test(self, request) -> ServiceDefinition:
        pk = request.POST.get("lab_test", "")
        if not pk.isdigit():
            raise ValidationError("Select a laboratory test first.")
        return get_object_or_404(ServiceDefinition, pk=pk, department=self.lab_department)

    def _handle_save(self, request, query: LabCatalogueQuery) -> dict:
        definition = LabTestFormParser.save(request, self.lab_department)
        return {
            "ok": True,
            "message": f"Saved “{definition.name}”.",
            "test": self._test_summary(definition),
            "redirect": query.url(test=definition.pk, saved=definition.pk),
        }

    def _handle_toggle(self, request, query: LabCatalogueQuery) -> dict:
        definition = self._get_test(request)
        definition.is_active = not definition.is_active
        definition.lab_template = {**(definition.lab_template or {}), "enabled": definition.is_active}
        definition.save(update_fields=["is_active", "lab_template"])
        state = "enabled" if definition.is_active else "disabled"
        return {
            "ok": True,
            "message": f"“{definition.name}” {state}.",
            "test": self._test_summary(definition),
            "redirect": query.url(test=definition.pk),
        }

    def _handle_delete(self, request, query: LabCatalogueQuery) -> dict:
        definition = self._get_test(request)
        return self._delete_definition(definition, query)

    def _delete_definition(self, definition: ServiceDefinition, query: LabCatalogueQuery) -> dict:
        name, pk = definition.name, definition.pk
        try:
            definition.delete()
        except (ProtectedError, RestrictedError):
            definition.is_active = False
            definition.lab_template = {**(definition.lab_template or {}), "enabled": False}
            definition.save(update_fields=["is_active", "lab_template"])
            return {
                "ok": True,
                "level": "warning",
                "deleted": False,
                "pk": pk,
                "is_active": False,
                "message": (
                    f"“{name}” has existing orders on file and cannot be deleted. "
                    "It has been disabled instead so history stays intact."
                ),
                "redirect": query.url(test=pk),
            }
        return {
            "ok": True,
            "deleted": True,
            "pk": pk,
            "is_active": False,
            "message": f"“{name}” deleted.",
            "redirect": query.url(),
        }

    def _handle_bulk(self, request, query: LabCatalogueQuery) -> dict:
        bulk = request.POST.get("lab_bulk_action", "")
        if bulk not in ("enable", "disable", "delete", "set_group"):
            raise ValidationError("Choose a bulk action.")
        ids = [value for value in request.POST.getlist("lab_test") if value.isdigit()]
        definitions = list(ServiceDefinition.objects.filter(pk__in=ids, department=self.lab_department))
        if not definitions:
            raise ValidationError("Select at least one test.")
        bulk_group = request.POST.get("lab_bulk_group", "").strip()
        results = []
        for definition in definitions:
            if bulk == "delete":
                outcome = self._delete_definition(definition, query)
                results.append({"pk": outcome["pk"], "deleted": outcome["deleted"], "is_active": outcome["is_active"]})
            elif bulk == "set_group":
                definition.lab_template = {**(definition.lab_template or {}), "group": bulk_group}
                definition.save(update_fields=["lab_template"])
                results.append({"pk": definition.pk, "deleted": False, "is_active": definition.is_active, "group": bulk_group})
            else:
                definition.is_active = bulk == "enable"
                definition.lab_template = {**(definition.lab_template or {}), "enabled": definition.is_active}
                definition.save(update_fields=["is_active", "lab_template"])
                results.append({"pk": definition.pk, "deleted": False, "is_active": definition.is_active})
        if bulk == "set_group":
            label = f"“{bulk_group}”" if bulk_group else LabGroupCatalog.UNGROUPED_LABEL
            message = f"Assigned {len(results)} test{'s' if len(results) != 1 else ''} to {label}."
        else:
            kept = sum(1 for row in results if bulk == "delete" and not row["deleted"])
            message = f"{len(results)} test{'s' if len(results) != 1 else ''} {bulk}d."
            if kept:
                message += f" {kept} could not be deleted because orders reference them and were disabled instead."
        return {"ok": True, "message": message, "results": results, "redirect": query.url()}

    def _handle_set_group(self, request, query: LabCatalogueQuery) -> dict:
        definition = self._get_test(request)
        group = request.POST.get("lab_group", "").strip()
        definition.lab_template = {**(definition.lab_template or {}), "group": group}
        definition.save(update_fields=["lab_template"])
        label = f"“{group}”" if group else LabGroupCatalog.UNGROUPED_LABEL
        return {
            "ok": True,
            "message": f"Moved {definition.name} to {label}.",
            "test": {"pk": definition.pk, "group": group},
            "redirect": query.url(),
        }

    def _handle_subtest(self, request, query: LabCatalogueQuery, action: str) -> dict:
        definition = self._get_test(request)
        items, note = LabParameterManager.apply_action(request, definition, action)
        return {
            "ok": True,
            "message": note,
            "subtests": items,
            "rows_html": render_to_string(self.rows_template_name, {"subtests": items}),
            "redirect": query.url(test=definition.pk),
        }

    @staticmethod
    def _test_summary(definition: ServiceDefinition) -> dict:
        template = definition.lab_template or {}
        return {
            "pk": definition.pk,
            "name": definition.name,
            "code": template.get("code") or "",
            "price": str(definition.price),
            "is_active": definition.is_active,
            "parameters": len(LabParameterManager.list_for(definition)),
        }

    @staticmethod
    def _respond(request, payload: dict, status: int = 200):
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse(payload, status=status)
        if payload.get("ok"):
            note = payload.get("message", "Saved.")
            if payload.get("level") == "warning":
                messages.warning(request, note)
            else:
                messages.success(request, note)
        else:
            messages.error(request, payload.get("error", "That change could not be saved."))
        return redirect(payload.get("redirect") or reverse("lab_master"))
