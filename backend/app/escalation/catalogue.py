"""A catalogue of common price index series: names and where they are published. No values, and
nothing here says that any law or contract requires a series: each entry is marked
``verify_source`` so the user checks the publisher's current series before relying on it."""

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class CatalogueEntry:
    key: str
    name_en: str
    name_ar: str
    country: str
    source: str
    unit: str
    verify_source: bool = True


CATALOGUE: Final[tuple[CatalogueEntry, ...]] = (
    CatalogueEntry(
        "sa_gastat_steel_rebar",
        "Steel reinforcement bars price index (Saudi Arabia)",
        "الرقم القياسي لأسعار حديد التسليح (السعودية)",
        "SA",
        "General Authority for Statistics (GASTAT), Saudi Arabia",
        "index points",
    ),
    CatalogueEntry(
        "sa_gastat_cement",
        "Cement price index (Saudi Arabia)",
        "الرقم القياسي لأسعار الإسمنت (السعودية)",
        "SA",
        "General Authority for Statistics (GASTAT), Saudi Arabia",
        "index points",
    ),
    CatalogueEntry(
        "sa_gastat_ready_mix",
        "Ready-mix concrete price index (Saudi Arabia)",
        "الرقم القياسي لأسعار الخرسانة الجاهزة (السعودية)",
        "SA",
        "General Authority for Statistics (GASTAT), Saudi Arabia",
        "index points",
    ),
    CatalogueEntry(
        "sa_gastat_diesel",
        "Diesel price index (Saudi Arabia)",
        "الرقم القياسي لأسعار الديزل (السعودية)",
        "SA",
        "General Authority for Statistics (GASTAT), Saudi Arabia",
        "index points",
    ),
    CatalogueEntry(
        "eg_capmas_steel",
        "Steel price index (Egypt)",
        "الرقم القياسي لأسعار الحديد (مصر)",
        "EG",
        "Central Agency for Public Mobilization and Statistics (CAPMAS), Egypt",
        "index points",
    ),
    CatalogueEntry(
        "eg_capmas_cement",
        "Cement price index (Egypt)",
        "الرقم القياسي لأسعار الأسمنت (مصر)",
        "EG",
        "Central Agency for Public Mobilization and Statistics (CAPMAS), Egypt",
        "index points",
    ),
    CatalogueEntry(
        "sa_sama_usd",
        "US dollar exchange rate against the Saudi riyal",
        "سعر صرف الدولار الأمريكي مقابل الريال السعودي",
        "SA",
        "Saudi Central Bank (SAMA)",
        "SAR per USD",
    ),
    CatalogueEntry(
        "eg_cbe_usd",
        "US dollar exchange rate against the Egyptian pound",
        "سعر صرف الدولار الأمريكي مقابل الجنيه المصري",
        "EG",
        "Central Bank of Egypt (CBE)",
        "EGP per USD",
    ),
    CatalogueEntry(
        "ae_construction_materials",
        "Construction materials price index (UAE)",
        "الرقم القياسي لأسعار مواد البناء (الإمارات)",
        "AE",
        "Federal Competitiveness and Statistics Centre (FCSC), UAE",
        "index points",
    ),
    CatalogueEntry(
        "qa_construction_materials",
        "Construction materials price index (Qatar)",
        "الرقم القياسي لأسعار مواد البناء (قطر)",
        "QA",
        "Planning and Statistics Authority (PSA), Qatar",
        "index points",
    ),
)
