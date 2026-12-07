"""Downloads and parses attached or local government contract PDF reports."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date
from pathlib import Path
from typing import Iterable

import pdfplumber
import requests
from pypdf import PdfReader

from config import Settings
from src.models import ContractAward

logger = logging.getLogger(__name__)

# Matches classic DoD / agency press-release paragraphs, e.g.:
# "AeroVironment Inc., Arlington, Virginia, was awarded a $14,500,000 firm-fixed-price contract..."
PROSE_AWARD_PATTERN = re.compile(
    r"(?P<company>[A-Z][A-Za-z0-9&.,'\- ]{2,90}?)"
    r"(?:,\s+[A-Z][A-Za-z .'-]+,\s+[A-Z][A-Za-z .'-]+,?)?"
    r"\s+(?:was|is|has been)\s+awarded\s+(?:a|an)\s+"
    r"(?:estimated\s+|maximum\s+|ceiling\s+|firm-fixed-price\s+|cost-plus-fixed-fee\s+|indefinite-delivery\s+)*"
    r"\$(?P<amount>[0-9,]+(?:\.[0-9]+)?)\s*(?P<scale>billion|million|thousand|B|M|K)?\b",
    re.IGNORECASE,
)

# Matches structured key-value lines like:
# "Winner: Acme Defense Corp | Award ID: W912HZ-26-C-0001 | Amount: $12,400,000"
KEY_VALUE_COMPANY_PATTERN = re.compile(
    r"(?:Winning\s+Company|Winner|Recipient|Contractor|Vendor)\s*[:\-]\s*(?P<company>[^\n|;]+)",
    re.IGNORECASE,
)
KEY_VALUE_AMOUNT_PATTERN = re.compile(
    r"(?:Contract\s+Amount|Award\s+Amount|Amount|Value|Total)\s*[:\-]\s*\$(?P<amount>[0-9,]+(?:\.[0-9]+)?)\s*(?P<scale>billion|million|thousand|B|M|K)?",
    re.IGNORECASE,
)
CONTRACT_ID_PATTERN = re.compile(
    r"\b([A-Z0-9]{4,6}-[0-9]{2}-[A-Z]-[0-9]{4}|[A-Z]{2,5}[0-9]{5,12}|PIID[:\s#]*[A-Z0-9\-]+)\b"
)

SCALE_MULTIPLIERS = {
    "billion": 1_000_000_000.0,
    "b": 1_000_000_000.0,
    "million": 1_000_000.0,
    "m": 1_000_000.0,
    "thousand": 1_000.0,
    "k": 1_000.0,
}


def parse_dollar_amount(amount_str: str, scale: str | None = None) -> float | None:
    cleaned = amount_str.replace("$", "").replace(",", "").strip()
    if not cleaned:
        return None
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if scale:
        multiplier = SCALE_MULTIPLIERS.get(scale.strip().lower(), 1.0)
        value *= multiplier
    return value if value > 0 else None


def _make_pdf_award_id(source_label: str, recipient: str, amount: float, raw_id: str | None = None) -> str:
    if raw_id:
        cleaned = re.sub(r"^PIID[:\s#]*", "", raw_id, flags=re.IGNORECASE).strip()
        if cleaned:
            return cleaned
    digest = hashlib.sha256(
        f"{source_label}|{recipient.lower()}|{round(amount, 2)}".encode("utf-8")
    ).hexdigest()[:12]
    return f"PDF-{digest.upper()}"


class PDFContractParser:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": settings.sec_user_agent})

    def collect_pdf_awards(self, linked_pdf_urls: Iterable[str] = ()) -> list[ContractAward]:
        """Collects awards from both local incoming PDFs and remote PDF URLs."""
        awards: list[ContractAward] = []

        # 1. Local PDFs placed in incoming_pdfs/
        if self.settings.incoming_pdfs_dir.exists():
            for pdf_path in sorted(self.settings.incoming_pdfs_dir.glob("*.pdf")):
                logger.info("Parsing local PDF report: %s", pdf_path.name)
                awards.extend(self.parse_pdf_file(pdf_path, source="pdf_local"))

        # 2. Remote PDF URLs (from award descriptions or PDF_FEED_URLS config)
        all_urls = sorted(set(list(linked_pdf_urls) + list(self.settings.pdf_feed_urls)))
        for url in all_urls:
            downloaded = self.download_pdf(url)
            if downloaded is not None:
                awards.extend(self.parse_pdf_file(downloaded, source="pdf_url", source_url=url))

        return awards

    def download_pdf(self, url: str) -> Path | None:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        target = self.settings.downloaded_pdfs_dir / f"report_{digest}.pdf"
        if target.exists() and target.stat().st_size > 0:
            return target
        try:
            resp = self.session.get(url, timeout=30)
            resp.raise_for_status()
            content_type = resp.headers.get("Content-Type", "").lower()
            if "pdf" not in content_type and not resp.content.startswith(b"%PDF"):
                logger.warning("URL %s did not return a valid PDF (Content-Type=%s).", url, content_type)
                return None
            target.write_bytes(resp.content)
            return target
        except requests.RequestException as exc:
            logger.warning("Failed to download PDF from %s: %s", url, exc)
            return None

    def parse_pdf_file(
        self,
        pdf_path: Path,
        source: str = "pdf_local",
        source_url: str = "",
    ) -> list[ContractAward]:
        text_chunks: list[str] = []
        table_awards: list[ContractAward] = []

        try:
            with pdfplumber.open(pdf_path) as pdf:
                for page in pdf.pages:
                    extracted = page.extract_text() or ""
                    if extracted.strip():
                        text_chunks.append(extracted)
                    for table in page.extract_tables() or []:
                        table_awards.extend(
                            self._extract_from_table(
                                table=table,
                                source_label=pdf_path.name,
                                source=source,
                                source_url=source_url,
                            )
                        )
        except Exception as exc:
            logger.warning("pdfplumber failed on %s (%s); falling back to pypdf.", pdf_path.name, exc)
            try:
                reader = PdfReader(str(pdf_path))
                for page in reader.pages:
                    extracted = page.extract_text() or ""
                    if extracted.strip():
                        text_chunks.append(extracted)
            except Exception as inner_exc:
                logger.error("pypdf also failed on %s: %s", pdf_path.name, inner_exc)
                return []

        full_text = "\n".join(text_chunks)
        text_awards = self.extract_awards_from_text(
            text=full_text,
            source_label=pdf_path.name,
            source=source,
            source_url=source_url,
        )

        # Deduplicate across table & prose extractions within the same PDF.
        combined: dict[str, ContractAward] = {}
        for item in table_awards + text_awards:
            combined.setdefault(item.award_id, item)
        return list(combined.values())

    def extract_awards_from_text(
        self,
        text: str,
        source_label: str,
        source: str = "pdf_local",
        source_url: str = "",
    ) -> list[ContractAward]:
        if not text.strip():
            return []

        today_str = date.today().isoformat()
        results: list[ContractAward] = []

        # Strategy 1: Structured key-value blocks separated by blank lines or dividers
        blocks = re.split(r"\n\s*\n|-{4,}", text)
        for block in blocks:
            company_match = KEY_VALUE_COMPANY_PATTERN.search(block)
            amount_match = KEY_VALUE_AMOUNT_PATTERN.search(block)
            if company_match and amount_match:
                company = company_match.group("company").strip(" .,-")
                amount = parse_dollar_amount(
                    amount_match.group("amount"), amount_match.group("scale")
                )
                if company and amount:
                    cid_match = CONTRACT_ID_PATTERN.search(block)
                    award_id = _make_pdf_award_id(
                        source_label, company, amount, cid_match.group(1) if cid_match else None
                    )
                    results.append(
                        ContractAward(
                            award_id=award_id,
                            recipient_name=company,
                            amount=amount,
                            awarding_agency=f"PDF Report ({source_label})",
                            award_date=today_str,
                            description=" ".join(block.split())[:400],
                            source=source,
                            source_url=source_url,
                        )
                    )

        # Strategy 2: Prose award announcements (DoD / SAM.gov style)
        normalized_text = re.sub(r"\s+", " ", text)
        for match in PROSE_AWARD_PATTERN.finditer(normalized_text):
            company = match.group("company").strip(" .,-;:")
            # Keep only the final sentence fragment before the match in case regex spanned a period
            if ". " in company:
                company = company.split(". ")[-1].strip()
            amount = parse_dollar_amount(match.group("amount"), match.group("scale"))
            if not company or not amount:
                continue

            snippet_start = max(0, match.start() - 40)
            snippet_end = min(len(normalized_text), match.end() + 260)
            snippet = normalized_text[snippet_start:snippet_end].strip()
            cid_match = CONTRACT_ID_PATTERN.search(snippet)
            award_id = _make_pdf_award_id(
                source_label, company, amount, cid_match.group(1) if cid_match else None
            )
            results.append(
                ContractAward(
                    award_id=award_id,
                    recipient_name=company,
                    amount=amount,
                    awarding_agency=f"PDF Report ({source_label})",
                    award_date=today_str,
                    description=snippet[:400],
                    source=source,
                    source_url=source_url,
                )
            )

        return results

    @staticmethod
    def _extract_from_table(
        table: list[list[str | None]],
        source_label: str,
        source: str,
        source_url: str,
    ) -> list[ContractAward]:
        if len(table) < 2:
            return []
        headers = [(cell or "").strip().lower() for cell in table[0]]
        company_idx = next(
            (i for i, h in enumerate(headers) if any(k in h for k in ("company", "vendor", "recipient", "winner", "contractor"))),
            None,
        )
        amount_idx = next(
            (i for i, h in enumerate(headers) if any(k in h for k in ("amount", "value", "award $", "total"))),
            None,
        )
        id_idx = next(
            (i for i, h in enumerate(headers) if any(k in h for k in ("award id", "contract", "piid", "number"))),
            None,
        )
        agency_idx = next(
            (i for i, h in enumerate(headers) if "agency" in h or "department" in h),
            None,
        )
        if company_idx is None or amount_idx is None:
            return []

        today_str = date.today().isoformat()
        awards: list[ContractAward] = []
        for row in table[1:]:
            if len(row) <= max(company_idx, amount_idx):
                continue
            company = (row[company_idx] or "").strip()
            raw_amount = (row[amount_idx] or "").strip()
            scale_match = re.search(r"\b(billion|million|thousand|[BMK])\b", raw_amount, re.IGNORECASE)
            num_match = re.search(r"[0-9,]+(?:\.[0-9]+)?", raw_amount)
            amount = (
                parse_dollar_amount(
                    num_match.group(0), scale_match.group(1) if scale_match else None
                )
                if num_match
                else None
            )
            if not company or not amount:
                continue

            raw_id = (row[id_idx] or "").strip() if id_idx is not None and len(row) > id_idx else None
            agency = (
                (row[agency_idx] or "").strip()
                if agency_idx is not None and len(row) > agency_idx and row[agency_idx]
                else f"PDF Report ({source_label})"
            )
            award_id = _make_pdf_award_id(source_label, company, amount, raw_id)
            awards.append(
                ContractAward(
                    award_id=award_id,
                    recipient_name=company,
                    amount=amount,
                    awarding_agency=agency,
                    award_date=today_str,
                    description=f"Extracted from table in {source_label}",
                    source=source,
                    source_url=source_url,
                )
            )
        return awards
