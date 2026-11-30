import asyncio
import datetime
import logging
import re
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.knowledge import KnowledgeEntity, KnowledgeSource
from app.schemas.knowledge import KnowledgeEntityCreate, KnowledgeRelationCreate
from app.services.knowledge_service import knowledge_service

logger = logging.getLogger(__name__)

# Realistic modern desktop Microsoft Edge headers to prevent blocking by Microsoft Learn & doc CDNs
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,de;q=0.8",
    "Sec-Ch-Ua": '"Chromium";v="124", "Microsoft Edge";v="124", "Not-A.Brand";v="99"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

# Standard Approved PowerShell Verbs
APPROVED_VERBS = {
    "Add", "Approve", "Assert", "Backup", "Block", "Build", "Checkpoint", "Clear", "Close",
    "Compare", "Complete", "Compress", "Confirm", "Connect", "Convert", "ConvertFrom", "ConvertTo",
    "Copy", "Debug", "Deny", "Disable", "Disconnect", "Dismount", "Edit", "Enable", "Enter",
    "Exit", "Expand", "Export", "Find", "Format", "Get", "Grant", "Group", "Hide", "Import",
    "Initialize", "Install", "Invoke", "Join", "Limit", "Lock", "Measure", "Merge", "Mount",
    "Move", "New", "Open", "Optimize", "Out", "Ping", "Protect", "Publish", "Read", "Receive",
    "Redo", "Register", "Remove", "Rename", "Repair", "Request", "Reset", "Resize", "Resolve",
    "Restart", "Restore", "Resume", "Revoke", "Save", "Search", "Select", "Send", "Set", "Show",
    "Skip", "Split", "Start", "Step", "Stop", "Submit", "Suspend", "Switch", "Sync", "Test",
    "Trace", "Unblock", "Undo", "Uninstall", "Unlock", "Unprotect", "Unpublish", "Unregister",
    "Update", "Use", "Wait", "Watch", "Write",
}


def normalize_github_url(url: str) -> tuple[str, bool]:
    """Convert github.com/.../blob/... markdown URLs to raw.githubusercontent.com for clean markdown ingestion."""
    # Pattern: https://github.com/owner/repo/blob/branch/path/to/file.md
    m = re.match(r"https?://(?:www\.)?github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.*)", url)
    if m:
        owner, repo, branch, path = m.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}", True
    if "raw.githubusercontent.com" in url:
        return url, True
    return url, False


def parse_github_tree_url(url: str) -> tuple[str, str, list[str]] | None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"github.com", "www.github.com"}:
        return None
    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    if len(parts) == 2:
        return parts[0], parts[1], []
    if len(parts) >= 4 and parts[2] == "tree":
        return parts[0], parts[1], parts[3:]
    return None


async def resolve_github_tree(
    client: httpx.AsyncClient, owner: str, repo: str, tree_path: list[str]
) -> tuple[str, str]:
    repo_api = f"https://api.github.com/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
    if not tree_path:
        response = await client.get(repo_api)
        response.raise_for_status()
        tree_path = [response.json()["default_branch"]]

    for split in range(len(tree_path), 0, -1):
        branch = "/".join(tree_path[:split])
        response = await client.get(f"{repo_api}/branches/{quote(branch, safe='')}")
        if response.status_code == 404:
            continue
        response.raise_for_status()
        return str(response.json()["commit"]["sha"]), "/".join(tree_path[split:])
    raise ValueError(f"GitHub branch not found for {owner}/{repo}")


class KnowledgeCrawlerManager:
    """Manages deep 24/7 background crawling of PowerShell documentation, GitHub repos, and PSGallery."""

    def __init__(self) -> None:
        self.is_running: bool = False
        self.continuous_mode: bool = False
        self.current_source_id: int | None = None
        self.current_source_name: str | None = None
        self.current_url: str | None = None
        self.progress_message: str = "Idle"
        self.pages_crawled: int = 0
        self.max_pages: int = 0
        self.entities_extracted: int = 0
        self.entities_created: int = 0
        self.entities_updated: int = 0
        self.entities_unchanged: int = 0
        self.queue_size: int = 0
        self.recent_logs: list[str] = []
        self._stop_requested: bool = False
        self._background_task: asyncio.Task[None] | None = None
        self._handoff_pending: bool = False

    def _log(self, message: str) -> None:
        """Add entry to recent in-memory activity logs."""
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        entry = f"[{timestamp}] {message}"
        self.recent_logs.append(entry)
        if len(self.recent_logs) > 30:
            self.recent_logs.pop(0)

    def get_status(self) -> dict[str, Any]:
        return {
            "is_running": self.is_running,
            "continuous_mode": self.continuous_mode,
            "source_id": self.current_source_id,
            "source_name": self.current_source_name,
            "current_url": self.current_url,
            "progress_message": self.progress_message,
            "pages_crawled": self.pages_crawled,
            "max_pages": self.max_pages,
            "entities_extracted": self.entities_extracted,
            "entities_created": self.entities_created,
            "entities_updated": self.entities_updated,
            "entities_unchanged": self.entities_unchanged,
            "queue_size": self.queue_size,
            "recent_logs": self.recent_logs,
        }

    def _finish_background_task(self, task: asyncio.Task[None]) -> None:
        if self._background_task is not task:
            return
        if not task.cancelled():
            error = task.exception()
            if error is not None:
                logger.error("Background crawler failed", exc_info=(type(error), error, error.__traceback__))
                self.progress_message = f"Crawler failed: {error}"
                self._log(self.progress_message)
        self.is_running = False
        self.continuous_mode = False
        self.current_source_id = None
        self.current_source_name = None
        self.current_url = None
        self._stop_requested = False
        self.queue_size = 0

    def stop_crawl(self) -> dict[str, Any]:
        if self.is_running:
            self._stop_requested = True
            self.continuous_mode = False
            # Cancel active background task if running so it aborts sleep/httpx immediately
            if self._background_task and not self._background_task.done() and not self._handoff_pending:
                self._background_task.cancel()
            self.progress_message = "Crawler stopped."
            self.current_url = None
            self._log("Crawler stopped by user request.")
            return {"status": "stopped", "message": "Crawler stopped."}
        self.progress_message = "Idle"
        return {"status": "idle", "message": "No active crawler to stop."}

    async def run_continuous_daemon(self) -> None:
        """24/7 background worker loop that periodically inspects registered sources."""
        logger.info("PowerShell Knowledge 24/7 Crawler daemon started.")
        self._log("24/7 continuous background crawler started.")
        try:
            while self.continuous_mode and not self._stop_requested:
                processed_any = False
                try:
                    db: Session = SessionLocal()
                    try:
                        now = datetime.datetime.utcnow()
                        # Minimum TTL: do not re-crawl sources unless at least 6 hours passed since last crawl
                        min_interval = datetime.timedelta(hours=6)
                        cutoff_time = now - min_interval

                        sources = (
                            db.query(KnowledgeSource)
                            .filter(
                                KnowledgeSource.is_active == True,  # noqa: E712
                                or_(
                                    KnowledgeSource.last_crawled_at == None,  # noqa: E711
                                    KnowledgeSource.last_crawled_at <= cutoff_time,
                                ),
                            )
                            .order_by(KnowledgeSource.last_crawled_at.asc().nullsfirst())
                            .all()
                        )
                        for src in sources:
                            if not self.continuous_mode or self._stop_requested:
                                break
                            if src.id is not None:
                                processed_any = True
                                await self._execute_crawl(int(src.id), db, max_depth=2, max_pages=30)
                            # Gentle pause between sources (15s) to avoid spamming networks
                            for _ in range(15):
                                if not self.continuous_mode or self._stop_requested:
                                    break
                                await asyncio.sleep(1.0)
                    finally:
                        db.close()
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.error(f"Error in continuous crawl loop: {e}", exc_info=True)
                    self._log(f"Continuous daemon error: {e}")
                    await asyncio.sleep(10.0)

                if not self.continuous_mode or self._stop_requested:
                    break

                # Full cycle completed: enter idle window so users can see the finished state
                # Wait 15 minutes before checking again
                idle_minutes = 15
                self.current_source_id = None
                self.current_source_name = None
                self.current_url = None
                status_suffix = "Cycle completed." if processed_any else "All sources fresh (TTL > 6h)."
                self._log(f"24/7 cycle completed. Resting for {idle_minutes} minutes ({status_suffix})")

                for elapsed in range(idle_minutes * 60):
                    if not self.continuous_mode or self._stop_requested:
                        break
                    remaining_sec = (idle_minutes * 60) - elapsed
                    rem_min = remaining_sec // 60
                    rem_sec = remaining_sec % 60
                    self.progress_message = f"Idle: {status_suffix} Next scan in {rem_min}m {rem_sec:02d}s"
                    await asyncio.sleep(1.0)
        finally:
            if self._background_task is asyncio.current_task():
                self.continuous_mode = False
                self.is_running = False
                self.progress_message = "Crawler stopped."
                self.current_source_id = None
                self.current_source_name = None
                self.current_url = None
                self._stop_requested = False
            self._log("24/7 background crawler ended.")

    def start_continuous(self) -> dict[str, Any]:
        """Start or enable continuous 24/7 background ingestion."""
        if self.is_running and self.continuous_mode:
            return {"status": "already_running", "message": "Continuous 24/7 crawler is already active."}

        # If a single ad-hoc crawl is running, don't interrupt it
        if self.is_running and not self.continuous_mode:
            return {"status": "busy", "message": f"Ad-hoc crawl currently running on '{self.current_source_name}'."}

        self.continuous_mode = True
        self._stop_requested = False
        self.is_running = True
        self.progress_message = "24/7 background crawler running..."
        self._log("Initiating 24/7 background crawler loop...")
        try:
            loop = asyncio.get_running_loop()
            self._background_task = loop.create_task(self.run_continuous_daemon())
        except RuntimeError:
            self._background_task = asyncio.create_task(self.run_continuous_daemon())
        self._background_task.add_done_callback(self._finish_background_task)
        return {"status": "started", "message": "24/7 continuous background crawler started."}

    def start_single_crawl(self, source_id: int, max_depth: int = 2, max_pages: int = 25) -> dict[str, Any]:
        """Start on-demand crawl as a cancellable background task."""
        # Return busy if an ad-hoc crawl is already active
        if self.is_running and not self.continuous_mode:
            return {"status": "busy", "message": f"Crawler is already active on '{self.current_source_name}'."}

        prev_daemon_task: asyncio.Task[None] | None = None
        # If continuous mode is running, pause/cancel daemon before ad-hoc crawl takes ownership
        if self.continuous_mode and self._background_task and not self._background_task.done():
            self._log("Pausing 24/7 continuous daemon for priority ad-hoc crawl.")
            self._stop_requested = True
            self._background_task.cancel()
            prev_daemon_task = self._background_task
            self.continuous_mode = False

        self.is_running = True
        self.continuous_mode = False
        self._stop_requested = False
        self._handoff_pending = prev_daemon_task is not None
        self.progress_message = "Waiting for crawler to stop..." if prev_daemon_task else "Starting on-demand crawl..."
        self._log(f"Requested single-source crawl for source ID {source_id} (limit: {max_pages} pages)...")

        async def _runner() -> None:
            try:
                if prev_daemon_task:
                    await asyncio.wait({prev_daemon_task})
                    if not prev_daemon_task.cancelled():
                        error = prev_daemon_task.exception()
                        if error is not None:
                            logger.error(
                                "Previous crawler failed during handoff",
                                exc_info=(type(error), error, error.__traceback__),
                            )
                self._handoff_pending = False

                if self._stop_requested:
                    self.progress_message = "Crawler stopped."
                    self._log("Crawl aborted prior to start due to stop request.")
                    return

                self.max_pages = max_pages
                self.progress_message = "Starting on-demand crawl..."
                db: Session = SessionLocal()
                try:
                    await self._execute_crawl(source_id, db, max_depth=max_depth, max_pages=max_pages)
                finally:
                    db.close()
            except asyncio.CancelledError:
                self.progress_message = "Crawler stopped."
                self._log("Single crawl cancelled.")
            except Exception as e:
                logger.error(f"Error during crawl of source {source_id}: {e}", exc_info=True)
                self.progress_message = f"Error: {e}"
                self._log(f"Error during crawl: {e}")
            finally:
                self._handoff_pending = False
                self.is_running = False
                self.current_source_id = None
                self.current_source_name = None
                self.current_url = None
                self._stop_requested = False
                self.queue_size = 0

        try:
            loop = asyncio.get_running_loop()
            self._background_task = loop.create_task(_runner())
        except RuntimeError:
            self._background_task = asyncio.create_task(_runner())
        self._background_task.add_done_callback(self._finish_background_task)

        return {"status": "started", "message": "Crawl job started in background."}

    async def crawl_source(
        self, source_id: int, db: Session, max_depth: int = 2, max_pages: int = 25
    ) -> dict[str, Any]:
        """Synchronous coroutine runner for a single knowledge source."""
        if self.is_running and not self.continuous_mode:
            return {"status": "busy", "message": f"Crawler is already active on '{self.current_source_name}'."}

        self.is_running = True
        self._stop_requested = False
        try:
            return await self._execute_crawl(source_id, db, max_depth=max_depth, max_pages=max_pages)
        finally:
            if not self.continuous_mode:
                self.is_running = False
                self.current_source_id = None
                self.current_source_name = None
                self.current_url = None
                self._stop_requested = False



    async def _execute_crawl(self, source_id: int, db: Session, max_depth: int, max_pages: int) -> dict[str, Any]:
        source = db.query(KnowledgeSource).filter(KnowledgeSource.id == source_id).first()
        if not source:
            self._log(f"Crawl target source ID {source_id} not found in database.")
            return {"status": "error", "message": "Source not found."}
        if not source.is_active:
            self._log(f"Crawl target source ID {source_id} is inactive.")
            return {"status": "error", "message": "Source is inactive."}

        self.current_source_id = int(source.id) if source.id is not None else 0
        self.current_source_name = str(source.name)
        self.pages_crawled = 0
        self.max_pages = max_pages
        self.entities_extracted = 0
        self.entities_created = 0
        self.entities_updated = 0
        self.entities_unchanged = 0
        self.progress_message = f"Crawling source {source.name}..."
        self._log(f"Started crawl on '{source.name}' (URL: {source.url or 'internal'}).")

        url = source.url
        if not url or not url.startswith("http"):
            self.progress_message = f"Simulating sync for internal source {source.name}..."
            await asyncio.sleep(0.5)
            self.pages_crawled = 1
            source.last_crawled_at = datetime.datetime.utcnow()
            db.commit()
            self._log(f"Internal source '{source.name}' sync complete.")
            return {"status": "success", "pages_crawled": 1, "entities_extracted": 0}

        # Crawl queue tracking: (url, current_depth)
        queue: list[tuple[str, int]] = []
        visited: set[str] = set()

        # Check for GitHub repository folder/tree URLs (e.g. github.com/MicrosoftDocs/.../tree/main/exchange)
        gh_tree = parse_github_tree_url(url)
        if gh_tree:
            owner, repo, tree_path = gh_tree
            self.progress_message = f"Querying GitHub tree index for {owner}/{repo}..."
            self._log(f"Detected GitHub repository {owner}/{repo}. Fetching tree index...")
            try:
                async with httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=25.0) as api_client:
                    revision, folder_path = await resolve_github_tree(api_client, owner, repo, tree_path)
                    tree_api = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{revision}?recursive=1"
                    tree_resp = await api_client.get(tree_api)
                    if tree_resp.status_code == 200:
                        tree_data = tree_resp.json()
                        if tree_data.get("truncated"):
                            raise ValueError(f"GitHub tree response for {owner}/{repo} is truncated")
                        prefix = folder_path.strip("/")
                        for item in tree_data.get("tree", []):
                            item_path = item.get("path", "")
                            if (not prefix or item_path.startswith(prefix + "/")) and item_path.endswith(".md"):
                                raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{revision}/{item_path}"
                                queue.append((raw_url, 0))
                        count_found = len(queue)
                        self._log(f"Discovered {count_found} PowerShell docs via GitHub API in '{folder_path}'.")
                    else:
                        tree_resp.raise_for_status()
                if not queue:
                    raise ValueError(f"No Markdown files found in {owner}/{repo}/{folder_path}")
            except (httpx.HTTPError, ValueError, KeyError) as e:
                logger.exception("Error resolving GitHub tree API")
                self.progress_message = f"GitHub tree lookup failed: {e}"
                self._log(self.progress_message)
                return {"status": "error", "message": self.progress_message}

        if not queue:
            # Normalize potential GitHub URLs
            start_url, is_raw_md = normalize_github_url(url)
            parsed_start = urlparse(start_url)
            base_domain = parsed_start.netloc.lower()
            queue = [(start_url, 0)]
        else:
            base_domain = "raw.githubusercontent.com"
        visited.clear()
        failures = 0

        async with httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=20.0, follow_redirects=True) as client:
            while queue and self.pages_crawled < max_pages:
                if self._stop_requested:
                    self.progress_message = "Crawl cancelled by user request."
                    self._log("Crawl interrupted by stop request.")
                    break

                self.queue_size = len(queue)
                current_url, depth = queue.pop(0)

                # Deduplicate URL (strip fragment & common query noise)
                clean_url = current_url.split("#")[0]
                if clean_url in visited:
                    continue
                visited.add(clean_url)
                self.current_url = clean_url

                self.progress_message = (
                    f"Crawling ({self.pages_crawled + 1}/{max_pages}): {clean_url[:65]}..."
                )

                try:
                    # Gentle throttle to avoid rate-limiting (1.5s in 24/7 background mode, 0.6s in ad-hoc)
                    crawl_delay = 1.5 if self.continuous_mode else 0.6
                    await asyncio.sleep(crawl_delay)

                    fetch_url, is_markdown = normalize_github_url(clean_url)
                    resp = await client.get(fetch_url)
                    if resp.status_code != 200:
                        failures += 1
                        logger.warning(f"Failed to fetch {clean_url}: status {resp.status_code}")
                        self._log(f"HTTP {resp.status_code} fetching {clean_url[:60]}")
                        continue

                    self.pages_crawled += 1
                    content_type = resp.headers.get("content-type", "")

                    if is_markdown or "text/plain" in content_type or clean_url.endswith(".md"):
                        extracted = self._parse_markdown_content(
                            resp.text, clean_url, source, db
                        )
                        self.entities_extracted += extracted
                        if extracted > 0:
                            self._log(f"Extracted {extracted} entities from {clean_url.split('/')[-1]}")
                    else:
                        extracted, new_links = self._parse_html_content(
                            resp.text, clean_url, source, db
                        )
                        self.entities_extracted += extracted
                        if extracted > 0:
                            self._log(f"Extracted {extracted} entities from {clean_url.split('/')[-1]}")

                        # Discover sublinks within boundary if not reached max_depth
                        if depth < max_depth:
                            for link in new_links:
                                link_clean = link.split("#")[0]
                                parsed_link = urlparse(link_clean)
                                # Boundary: Stay on same domain or official doc paths
                                if (
                                    parsed_link.netloc.lower() == base_domain
                                    and link_clean not in visited
                                    and self._is_relevant_doc(link_clean)
                                ):
                                    queue.append((link_clean, depth + 1))

                except asyncio.CancelledError:
                    self.progress_message = "Crawl cancelled."
                    self._log("Crawl cancelled asynchronously.")
                    raise
                except Exception as e:
                    failures += 1
                    logger.exception(f"Error processing {clean_url}")
                    self._log(f"Fetch error ({clean_url[:40]}): {e}")

        if self._stop_requested:
            self.queue_size = 0
            self.progress_message = "Crawler stopped."
            return {"status": "cancelled", "pages_crawled": self.pages_crawled}
        if self.pages_crawled == 0:
            self.queue_size = 0
            self.progress_message = "Crawl failed: no pages were fetched."
            self._log(self.progress_message)
            return {"status": "error", "message": self.progress_message}
        if failures == 0:
            source.last_crawled_at = datetime.datetime.utcnow()
            db.commit()
        self.queue_size = 0
        if self._stop_requested:
            self.progress_message = "Crawler stopped."
        else:
            diff_msg = (
                f"({self.entities_created} new, {self.entities_updated} updated, "
                f"{self.entities_unchanged} unchanged)"
            )
            status = "Partial" if failures else "Done"
            self.progress_message = (
                f"{status}. Processed {self.pages_crawled} page(s), "
                f"extracted {self.entities_extracted} entity/cmdlet(s) {diff_msg}; {failures} failed."
            )
            self._log(
                f"Completed '{source.name}': {self.pages_crawled} pages, "
                f"{self.entities_extracted} entities {diff_msg}."
            )
        return {
            "status": "cancelled" if self._stop_requested else "partial" if failures else "success",
            "pages_crawled": self.pages_crawled,
            "failed_pages": failures,
            "entities_extracted": self.entities_extracted,
            "entities_created": self.entities_created,
            "entities_updated": self.entities_updated,
            "entities_unchanged": self.entities_unchanged,
        }

    def _is_relevant_doc(self, url: str) -> bool:
        """Filter URLs to follow cmdlet references, modules, REST API references, and .NET classes."""
        lower = url.lower()
        # Avoid binary assets, logins, switch-language or search links
        if any(ext in lower for ext in [".png", ".jpg", ".svg", ".zip", ".pdf", ".css", ".js"]):
            return False
        if any(skip in lower for skip in ["login", "signin", "logout", "locale", "toc.json"]):
            return False

        # Match PowerShell doc patterns
        if "/powershell/module/" in lower or "/powershell/scripting/" in lower:
            return True
        if "powershellgallery.com/packages/" in lower:
            return True
        # Match Microsoft Graph and REST API docs
        if "/graph/api/" in lower or "/defender-endpoint/api/" in lower or "/api/" in lower:
            return True
        # Match Microsoft Defender XDR and Advanced Hunting schema docs
        if "/defender-xdr/" in lower or "advanced-hunting-" in lower:
            return True
        # Match .NET API docs (WinForms, WPF, System.*)
        if "/dotnet/api/" in lower:
            return True
        return bool(lower.endswith(".md"))

    def _parse_markdown_content(
        self, markdown_text: str, url: str, source: KnowledgeSource, db: Session
    ) -> int:
        """Parse raw PowerShell markdown (e.g. from MicrosoftDocs/PowerShell-Docs or community repos)."""
        extracted_count = 0
        trust_val = float(source.trust_level) if source.trust_level is not None else 1.0

        # Extract YAML Frontmatter if present
        meta: dict[str, str] = {}
        fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n", markdown_text, re.DOTALL)
        body = markdown_text
        if fm_match:
            fm_text = fm_match.group(1)
            body = markdown_text[fm_match.end():]
            for line in fm_text.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.strip()

        module_name = meta.get("module name") or meta.get("module") or None
        doc_title = meta.get("title")

        # Extract main title (# Cmdlet-Name)
        h1_match = re.search(r"^#\s+([A-Za-z]+-[A-Za-z0-9]+)", body, re.MULTILINE)
        cmdlet_name = h1_match.group(1) if h1_match else (doc_title if doc_title and "-" in doc_title else None)

        # Synopsis extraction
        synopsis = ""
        syn_match = re.search(r"##\s+SYNOPSIS\s*\n+([^\n#]+)", body, re.IGNORECASE)
        if syn_match:
            synopsis = syn_match.group(1).strip()

        # Syntax extraction
        syntax_blocks: list[str] = []
        syntax_match = re.search(r"##\s+SYNTAX\s*\n+(.*?)(?=\n##|\Z)", body, re.DOTALL | re.IGNORECASE)
        if syntax_match:
            code_blocks = re.findall(r"```(?:powershell)?\s*\n(.*?)\n```", syntax_match.group(1), re.DOTALL)
            syntax_blocks = [cb.strip() for cb in code_blocks if cb.strip()]

        # Parameter extraction
        params_found: list[str] = []
        param_section = re.search(r"##\s+PARAMETERS\s*\n+(.*?)(?=\n##|\Z)", body, re.DOTALL | re.IGNORECASE)
        if param_section:
            params = re.findall(r"###\s+-([A-Za-z0-9_]+)", param_section.group(1))
            params_found = list(dict.fromkeys(params))

        if cmdlet_name and self._is_valid_cmdlet(cmdlet_name):
            # Upsert Cmdlet entity
            cmdlet_entity, outcome = knowledge_service.upsert_entity(
                db,
                KnowledgeEntityCreate(
                    canonical_name=cmdlet_name,
                    category="cmdlet",
                    description=synopsis or f"Official PowerShell cmdlet documentation for {cmdlet_name}.",
                    tags=["cmdlet", "powershell", str(source.source_type)],
                    source_id=source.id,
                    source_url=url,
                    source_type=str(source.source_type),
                    module_name=module_name,
                    trust_level=trust_val,
                    confidence_score=1.0,
                    structured_details={
                        "syntax": syntax_blocks[:5],
                        "parameters": params_found[:20],
                        "module": module_name,
                        "url": url,
                    },
                ),
            )
            extracted_count += 1
            if outcome == "created":
                self.entities_created += 1
            elif outcome == "updated":
                self.entities_updated += 1
            else:
                self.entities_unchanged += 1

            # Auto-link relation: cmdlet -> module
            if module_name and cmdlet_entity and cmdlet_entity.id:
                mod_entity, _ = knowledge_service.upsert_entity(
                    db,
                    KnowledgeEntityCreate(
                        canonical_name=module_name,
                        category="module",
                        description=f"PowerShell module containing {cmdlet_name} and related cmdlets.",
                        tags=["module", "powershell"],
                        source_id=source.id,
                        source_url=url,
                        source_type=str(source.source_type),
                        trust_level=trust_val,
                        confidence_score=1.0,
                    ),
                )
                if mod_entity and mod_entity.id:
                    knowledge_service.add_relation(
                        db,
                        KnowledgeRelationCreate(
                            from_entity_id=cmdlet_entity.id,
                            to_entity_id=mod_entity.id,
                            relation_type="requires_module",
                            description=f"{cmdlet_name} is exported by module {module_name}",
                            confidence=1.0,
                        ),
                    )

        # Also find any other referenced cmdlets in markdown code blocks
        ps_code_blocks = re.findall(r"```(?:powershell)?\s*\n(.*?)\n```", body, re.DOTALL)
        for block in ps_code_blocks[:10]:
            found_cmds = self._extract_cmdlets_from_code(block)
            for cmd in found_cmds:
                if cmd != cmdlet_name and self._is_valid_cmdlet(cmd):
                    ref_entity, ref_outcome = knowledge_service.upsert_entity(
                        db,
                        KnowledgeEntityCreate(
                            canonical_name=cmd,
                            category="cmdlet",
                            description=f"Referenced PowerShell cmdlet in verified documentation from {url}.",
                            tags=["cmdlet", "referenced"],
                            source_id=source.id,
                            source_url=url,
                            source_type=str(source.source_type),
                            module_name=module_name,
                            trust_level=trust_val * 0.95,
                            confidence_score=0.9,
                            structured_details={"discovered_in": cmdlet_name, "url": url},
                        ),
                    )
                    extracted_count += 1
                    if ref_outcome == "created":
                        self.entities_created += 1
                    elif ref_outcome == "updated":
                        self.entities_updated += 1
                    else:
                        self.entities_unchanged += 1
                    # Auto-link related_to relation between primary cmdlet and referenced cmdlet
                    if cmdlet_name and ref_entity and ref_entity.id:
                        primary_ent = (
                            db.query(KnowledgeEntity)
                            .filter(KnowledgeEntity.canonical_name.ilike(cmdlet_name))
                            .first()
                        )
                        if primary_ent and primary_ent.id and primary_ent.id != ref_entity.id:
                            knowledge_service.add_relation(
                                db,
                                KnowledgeRelationCreate(
                                    from_entity_id=primary_ent.id,
                                    to_entity_id=ref_entity.id,
                                    relation_type="related_to",
                                    description=f"Referenced together in documentation workflow at {url}",
                                    confidence=0.85,
                                ),
                            )

        return extracted_count

    def _parse_html_content(
        self, html_text: str, url: str, source: KnowledgeSource, db: Session
    ) -> tuple[int, list[str]]:
        """Parse HTML page from Microsoft Learn, PSGallery, or technical blog, extracting cmdlets and outbound links."""
        extracted_count = 0
        discovered_links: list[str] = []
        soup = BeautifulSoup(html_text, "html.parser")
        trust_val = float(source.trust_level) if source.trust_level is not None else 1.0

        # Collect sublinks
        for a in soup.find_all("a", href=True):
            href = a.get("href")
            if isinstance(href, str) and href:
                full_url = urljoin(url, href)
                discovered_links.append(full_url)

        # 1. Check if page is a Cmdlet Reference page (e.g., h1 has Verb-Noun)
        h1 = soup.find("h1")
        h1_text = h1.get_text().strip() if h1 else ""
        candidate_cmd = h1_text.split()[0] if h1_text else ""

        # Extract synopsis/description from paragraph
        description = ""
        meta_desc = soup.find("meta", attrs={"name": "description"})
        if meta_desc and hasattr(meta_desc, "get") and meta_desc.get("content"):
            description = str(meta_desc.get("content")).strip()[:500]
        else:
            for p in soup.find_all("p"):
                p_text = p.get_text().strip()
                # Ignore switch to edge warning
                if "browser is no longer supported" in p_text.lower():
                    continue
                if len(p_text) > 25:
                    description = p_text[:400]
                    break

        # Module name if mentioned in breadcrumbs or metadata
        module_name: str | None = None
        if "/powershell/module/" in url.lower():
            parts = url.lower().split("/powershell/module/")[1].split("/")
            if parts and parts[0]:
                module_name = parts[0]
        elif "powershellgallery.com/packages/" in url.lower():
            parts = url.lower().split("powershellgallery.com/packages/")[1].split("/")
            if parts and parts[0]:
                module_name = parts[0]
        elif "/dotnet/api/" in url.lower():
            parts = url.lower().split("/dotnet/api/")[1].split("?")[0].split("/")
            if parts and parts[0]:
                # Namespace e.g. System.Windows.Forms
                ns_parts = parts[0].split(".")
                module_name = ".".join(ns_parts[:-1]) if len(ns_parts) > 1 else parts[0]
        elif "/graph/api/" in url.lower() or "/defender-endpoint/api/" in url.lower() or "/api/" in url.lower():
            module_name = "Microsoft.Graph / REST API"

        # Extract code blocks
        code_snippets: list[str] = [code.get_text() for code in soup.find_all(["code", "pre"])[:15]]
        syntax_blocks: list[str] = [s.strip() for s in code_snippets if len(s) < 300][:5]

        # Extract tables (e.g. REST API Properties, Parameters, KQL table columns, or .NET members)
        prop_headers = {"property", "property (id)", "name", "parameter", "field", "column name", "column"}
        table_properties: list[dict[str, str]] = []
        for table in soup.find_all("table")[:5]:
            headers = [th.get_text().strip().lower() for th in table.find_all("th")]
            matched_header = next((h for h in headers if any(ph in h for ph in prop_headers)), None)
            if matched_header:
                name_idx = headers.index(matched_header)
                type_idx = next((i for i, h in enumerate(headers) if "type" in h), -1)
                desc_idx = next((i for i, h in enumerate(headers) if "description" in h or "comments" in h), -1)

                for tr in table.find_all("tr")[1:50]:
                    cells = [td.get_text().strip() for td in tr.find_all("td")]
                    if len(cells) > name_idx and cells[name_idx]:
                        prop_info = {"name": cells[name_idx]}
                        if type_idx != -1 and len(cells) > type_idx:
                            prop_info["type"] = cells[type_idx]
                        if desc_idx != -1 and len(cells) > desc_idx:
                            prop_info["description"] = cells[desc_idx][:250]
                        table_properties.append(prop_info)

        primary_ent = None
        if self._is_valid_cmdlet(candidate_cmd):
            primary_ent, outcome = knowledge_service.upsert_entity(
                db,
                KnowledgeEntityCreate(
                    canonical_name=candidate_cmd,
                    category="cmdlet",
                    description=description or f"PowerShell cmdlet documentation from {url}",
                    tags=["cmdlet", "official_doc", str(source.source_type)],
                    source_id=source.id,
                    source_url=url,
                    source_type=str(source.source_type),
                    module_name=module_name,
                    trust_level=trust_val,
                    confidence_score=1.0,
                    structured_details={"syntax": syntax_blocks, "url": url, "module": module_name},
                ),
            )
            extracted_count += 1
            if outcome == "created":
                self.entities_created += 1
            elif outcome == "updated":
                self.entities_updated += 1
            else:
                self.entities_unchanged += 1
        elif "/dotnet/api/" in url.lower() and h1_text:
            # .NET Class, Enum, Interface, or Struct
            net_name = h1_text.replace(" Class", "").replace(" Struct", "").replace(" Interface", "").strip()
            entity_cat = "dotnet_class"
            dotnet_specs: dict[str, Any] = {
                "url": url,
                "namespace": module_name,
                "properties": table_properties[:30],
                "syntax": syntax_blocks[:3],
            }
            primary_ent, outcome = knowledge_service.upsert_entity(
                db,
                KnowledgeEntityCreate(
                    canonical_name=net_name,
                    category=entity_cat,
                    description=description or f".NET API documentation for {net_name}",
                    tags=["dotnet", "gui" if "forms" in url.lower() or "wpf" in url.lower() else "api"],
                    source_id=source.id,
                    source_url=url,
                    source_type=str(source.source_type),
                    module_name=module_name,
                    trust_level=trust_val,
                    confidence_score=1.0,
                    structured_details=dotnet_specs,
                ),
            )
            extracted_count += 1
            if outcome == "created":
                self.entities_created += 1
            elif outcome == "updated":
                self.entities_updated += 1
            else:
                self.entities_unchanged += 1
        elif ("/api/" in url.lower() or table_properties) and h1_text:
            # REST API Endpoint / Schema (Graph API, Defender for Endpoint, etc.)
            api_name = h1_text
            # Extract HTTP endpoints from code blocks if available
            endpoints: list[str] = [
                s for s in syntax_blocks if any(verb in s for verb in ["GET", "POST", "PATCH", "DELETE", "PUT"])
            ]
            api_specs: dict[str, Any] = {
                "url": url,
                "endpoints": endpoints[:5],
                "properties": table_properties[:40],
            }
            primary_ent, outcome = knowledge_service.upsert_entity(
                db,
                KnowledgeEntityCreate(
                    canonical_name=api_name,
                    category="api_endpoint",
                    description=description or f"API Reference documentation from {url}",
                    tags=["api", "rest", "schema", "graph" if "graph" in url.lower() else "defender"],
                    source_id=source.id,
                    source_url=url,
                    source_type=str(source.source_type),
                    module_name=module_name,
                    trust_level=trust_val,
                    confidence_score=1.0,
                    structured_details=api_specs,
                ),
            )
            extracted_count += 1
            if outcome == "created":
                self.entities_created += 1
            elif outcome == "updated":
                self.entities_updated += 1
            else:
                self.entities_unchanged += 1

            # Auto-link schema relations: find other tables/APIs that share common join keys
            if primary_ent and primary_ent.id and table_properties:
                curr_prop_names = {p["name"].lower(): p["name"] for p in table_properties if "name" in p}
                common_join_keys = {"cveid", "deviceid", "userid", "aaddeviceid", "accountname", "sha256"}
                found_keys = common_join_keys.intersection(curr_prop_names.keys())

                if found_keys:
                    other_tables = (
                        db.query(KnowledgeEntity)
                        .filter(
                            KnowledgeEntity.category == "api_endpoint",
                            KnowledgeEntity.id != primary_ent.id,
                        )
                        .all()
                    )
                    for ot in other_tables:
                        if not ot.id or not ot.structured_details:
                            continue
                        ot_props = ot.structured_details.get("properties", [])
                        ot_prop_names = {p["name"].lower() for p in ot_props if isinstance(p, dict) and "name" in p}
                        shared_keys = found_keys.intersection(ot_prop_names)
                        for sk in shared_keys:
                            actual_key_name = curr_prop_names[sk]
                            knowledge_service.add_relation(
                                db,
                                KnowledgeRelationCreate(
                                    from_entity_id=primary_ent.id,
                                    to_entity_id=ot.id,
                                    relation_type="joins_with",
                                    description=(
                                        f"{primary_ent.canonical_name} and {ot.canonical_name} "
                                        f"share a possible join key '{actual_key_name}'"
                                    ),
                                    confidence=0.4,
                                ),
                            )

        # Auto-link relation: cmdlet -> module
        if self._is_valid_cmdlet(candidate_cmd) and module_name and primary_ent and primary_ent.id:
            mod_entity, _ = knowledge_service.upsert_entity(
                db,
                KnowledgeEntityCreate(
                    canonical_name=module_name,
                    category="module",
                    description=f"PowerShell module containing {candidate_cmd} and related cmdlets.",
                    tags=["module", "powershell"],
                    source_id=source.id,
                    source_url=url,
                    source_type=str(source.source_type),
                    trust_level=trust_val,
                    confidence_score=1.0,
                ),
            )
            if mod_entity and mod_entity.id:
                knowledge_service.add_relation(
                    db,
                    KnowledgeRelationCreate(
                        from_entity_id=primary_ent.id,
                        to_entity_id=mod_entity.id,
                        relation_type="requires_module",
                        description=f"{candidate_cmd} is exported by module {module_name}",
                        confidence=1.0,
                    ),
                )

        # 2. Extract any PowerShell cmdlets listed in text or code blocks on the page
        body_text = soup.get_text()
        all_found = self._extract_cmdlets_from_code(body_text)
        for cmd in set(all_found):
            if cmd != candidate_cmd and self._is_valid_cmdlet(cmd):
                ref_ent, ref_outcome = knowledge_service.upsert_entity(
                    db,
                    KnowledgeEntityCreate(
                        canonical_name=cmd,
                        category="cmdlet",
                        description=f"Discovered in PowerShell reference at {url}.",
                        tags=["cmdlet", "discovered"],
                        source_id=source.id,
                        source_url=url,
                        source_type=str(source.source_type),
                        module_name=module_name,
                        trust_level=trust_val * 0.9,
                        confidence_score=0.85,
                        structured_details={"discovered_on": url, "module": module_name},
                    ),
                )
                extracted_count += 1
                if ref_outcome == "created":
                    self.entities_created += 1
                elif ref_outcome == "updated":
                    self.entities_updated += 1
                else:
                    self.entities_unchanged += 1

                # Auto-link related_to relation between primary cmdlet and referenced cmdlet
                if primary_ent and primary_ent.id and ref_ent and ref_ent.id and primary_ent.id != ref_ent.id:
                    knowledge_service.add_relation(
                        db,
                        KnowledgeRelationCreate(
                            from_entity_id=primary_ent.id,
                            to_entity_id=ref_ent.id,
                            relation_type="related_to",
                            description=f"Referenced together in PowerShell reference at {url}",
                            confidence=0.8,
                        ),
                    )

        return extracted_count, discovered_links

    def _is_valid_cmdlet(self, name: str) -> bool:
        """Validate if a string strictly follows the PowerShell Verb-Noun standard with an approved verb."""
        if not name or "-" not in name:
            return False
        parts = name.split("-", 1)
        if len(parts) != 2:
            return False
        verb, noun = parts[0], parts[1]
        # Ignore HTML links, file extensions, or css classes
        if "." in noun or "/" in noun or "\\" in noun or len(noun) < 2:
            return False
        return verb in APPROVED_VERBS and bool(re.match(r"^[A-Za-z0-9_]+$", noun))

    def _extract_cmdlets_from_code(self, text: str) -> list[str]:
        """Find all Verb-Noun occurrences matching approved PowerShell verbs."""
        tokens = re.findall(r"\b([A-Z][a-zA-Z]+-[A-Z][a-zA-Z0-9]+)\b", text)
        valid: list[str] = []
        for t in tokens:
            verb = t.split("-")[0]
            if verb in APPROVED_VERBS:
                valid.append(t)
        return valid


crawler_manager = KnowledgeCrawlerManager()
