import argparse
import json
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

import requests


SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

DEFAULT_TICKERS = ["TSLA", "F", "GM", "NVDA", "ALB"]
DEFAULT_USER_AGENT = "GraphRAG SEC 10-K demo contact@example.com"


@dataclass(frozen=True)
class Company:
    ticker: str
    cik: str
    title: str


@dataclass(frozen=True)
class Filing:
    company: Company
    accession: str
    filing_date: str
    report_date: str
    document: str


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() in {"script", "style", "table"}:
            self.skip_depth += 1
        if tag.lower() in {"p", "div", "br", "li", "tr", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "table"} and self.skip_depth:
            self.skip_depth -= 1
        if tag.lower() in {"p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        return "".join(self.parts)


def request_json(url: str, headers: dict[str, str]) -> dict:
    response = requests.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def request_text(url: str, headers: dict[str, str]) -> str:
    response = requests.get(url, headers=headers, timeout=60)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    return response.text


def normalize_cik(cik: int | str) -> str:
    return str(cik).zfill(10)


def load_companies(headers: dict[str, str]) -> dict[str, Company]:
    raw = request_json(SEC_TICKERS_URL, headers)
    companies: dict[str, Company] = {}
    for item in raw.values():
        ticker = item["ticker"].upper()
        companies[ticker] = Company(
            ticker=ticker,
            cik=normalize_cik(item["cik_str"]),
            title=item["title"],
        )
    return companies


def latest_10k(company: Company, headers: dict[str, str]) -> Filing:
    data = request_json(SEC_SUBMISSIONS_URL.format(cik=company.cik), headers)
    recent = data["filings"]["recent"]
    for form, accession, filing_date, report_date, document in zip(
        recent["form"],
        recent["accessionNumber"],
        recent["filingDate"],
        recent["reportDate"],
        recent["primaryDocument"],
    ):
        if form == "10-K":
            return Filing(
                company=company,
                accession=accession,
                filing_date=filing_date,
                report_date=report_date,
                document=document,
            )
    raise RuntimeError(f"No 10-K filing found for {company.ticker}")


def filing_url(filing: Filing) -> str:
    cik_for_archive = str(int(filing.company.cik))
    accession = filing.accession.replace("-", "")
    return SEC_ARCHIVES_URL.format(
        cik=cik_for_archive,
        accession=accession,
        document=filing.document,
    )


def html_to_text(html: str) -> str:
    parser = TextExtractor()
    parser.feed(html)
    text = parser.text()
    text = re.sub(r"&nbsp;?", " ", text)
    text = re.sub(r"\r", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def find_item_positions(text: str) -> list[tuple[str, int]]:
    pattern = re.compile(
        r"(?im)^\s*item\s+"
        r"(1a|1b|1c|1|2|3|4|5|6|7a|7|8|9a|9b|9c|9|10|11|12|13|14|15)"
        r"\.?\s+"
    )
    positions: list[tuple[str, int]] = []
    seen_at: set[tuple[str, int]] = set()
    for match in pattern.finditer(text):
        item = match.group(1).lower()
        key = (item, match.start())
        if key not in seen_at:
            positions.append((item, match.start()))
            seen_at.add(key)
    return positions


def section_between(text: str, positions: list[tuple[str, int]], start_item: str, end_items: Iterable[str]) -> str:
    start_item = start_item.lower()
    end_set = {item.lower() for item in end_items}
    starts = [pos for item, pos in positions if item == start_item]
    if not starts:
        return ""

    # The first occurrences are often table-of-contents entries. Longer later sections
    # usually contain the actual filing body, so prefer the candidate with most text.
    best = ""
    for start in starts:
        end = len(text)
        for item, pos in positions:
            if pos > start and item in end_set:
                end = pos
                break
        candidate = text[start:end].strip()
        if len(candidate) > len(best):
            best = candidate
    return best


def extract_business_sections(text: str) -> dict[str, str]:
    positions = find_item_positions(text)
    sections = {
        "Item 1. Business": section_between(text, positions, "1", ["1a"]),
        "Item 1A. Risk Factors": section_between(text, positions, "1a", ["1b", "1c", "2"]),
        "Item 7. Management Discussion and Analysis": section_between(text, positions, "7", ["7a", "8"]),
    }
    return {name: value for name, value in sections.items() if len(value) >= 500}


def safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_").lower()


def build_company_text(filing: Filing, sections: dict[str, str], source_url: str) -> str:
    chunks = [
        f"# Company: {filing.company.title}",
        f"# Ticker: {filing.company.ticker}",
        f"# CIK: {filing.company.cik}",
        f"# Filing: 10-K",
        f"# Filing Date: {filing.filing_date}",
        f"# Report Date: {filing.report_date}",
        f"# Source: {source_url}",
        "",
    ]
    for section_name, section_text in sections.items():
        chunks.extend([f"## {section_name}", "", section_text.strip(), ""])
    return "\n".join(chunks).strip() + "\n"


def download_one(company: Company, headers: dict[str, str], output_dir: Path) -> Path:
    filing = latest_10k(company, headers)
    url = filing_url(filing)
    html = request_text(url, headers)
    text = html_to_text(html)
    sections = extract_business_sections(text)
    if not sections:
        sections = {"Full 10-K Text": text}

    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{safe_filename(company.ticker)}_{filing.report_date}_10k.txt"
    output_path = output_dir / filename
    output_path.write_text(build_company_text(filing, sections, url), encoding="utf-8")
    return output_path


def combine_files(paths: list[Path], output_file: Path) -> None:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    combined: list[str] = []
    for path in paths:
        combined.append(path.read_text(encoding="utf-8").strip())
    output_file.write_text("\n\n" + "\n\n".join(combined) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download latest SEC 10-K filings and prepare a GraphRAG input file."
    )
    parser.add_argument(
        "--tickers",
        nargs="+",
        default=DEFAULT_TICKERS,
        help="Company tickers to download. Default: TSLA F GM NVDA ALB",
    )
    parser.add_argument(
        "--output-dir",
        default="input/sec_10k",
        help="Directory for per-company cleaned 10-K text files.",
    )
    parser.add_argument(
        "--combined-output",
        default="input/book.txt",
        help="Combined GraphRAG input file. Use the existing input/book.txt by default.",
    )
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="SEC requires a descriptive User-Agent with contact information.",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.2,
        help="Delay between SEC requests in seconds.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    headers = {
        "User-Agent": args.user_agent,
        "Accept-Encoding": "gzip, deflate",
        "Host": "www.sec.gov",
    }
    data_headers = {
        "User-Agent": args.user_agent,
        "Accept-Encoding": "gzip, deflate",
    }

    companies = load_companies(headers)
    output_dir = Path(args.output_dir)
    downloaded: list[Path] = []

    for ticker in [ticker.upper() for ticker in args.tickers]:
        if ticker not in companies:
            raise ValueError(f"Ticker not found in SEC company list: {ticker}")
        company = companies[ticker]
        path = download_one(company, data_headers, output_dir)
        downloaded.append(path)
        print(f"Downloaded {ticker}: {path}")
        time.sleep(args.sleep)

    combine_files(downloaded, Path(args.combined_output))
    print(f"Combined GraphRAG input written to {args.combined_output}")


if __name__ == "__main__":
    main()
