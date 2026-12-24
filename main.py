import os
import sys
import subprocess
import re
import threading
import traceback
from queue import Queue
from urllib.parse import unquote

import utils
import downloader
import requests

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

if os.path.isfile(os.path.join(DOWNLOAD_DIR, "deleteme.txt")):
    os.remove(os.path.join(DOWNLOAD_DIR, "deleteme.txt"))


def clear():
    subprocess.run("cls" if os.name == "nt" else "clear", shell=True)


def build_indexes():
    indexes = ({}, {})
    for file in os.listdir(DOWNLOAD_DIR):
        if file.lower().endswith((".cbz", ".cbr")):
            add_file_to_indexes(indexes, os.path.join(DOWNLOAD_DIR, file))
    return indexes


def add_file_to_indexes(indexes, path):
    named_index, raw_index = indexes
    base = os.path.basename(path)
    raw_index[base.lower()] = path
    comic, issue, year = utils.parse_comic_filename(base)
    if comic and issue:
        key = (utils.normalize_comic_name(comic), utils.normalize_issue(issue))
        year_int = int(year) if year and year.isdigit() else None
        entries = named_index.setdefault(key, [])
        entries[:] = [(y, p) for y, p in entries if p != path]
        entries.append((year_int, path))


def remove_file_from_indexes(indexes, path):
    named_index, raw_index = indexes
    base = os.path.basename(path)
    raw_index.pop(base.lower(), None)
    comic, issue, _ = utils.parse_comic_filename(base)
    if comic and issue:
        key = (utils.normalize_comic_name(comic), utils.normalize_issue(issue))
        entries = [e for e in named_index.get(key, []) if e[1] != path]
        if entries:
            named_index[key] = entries
        else:
            named_index.pop(key, None)


def find_existing(
    indexes, raw_filename=None, comic=None, issue=None, year=None, year_range=None
):
    named_index, raw_index = indexes
    if raw_filename:
        raw_path = raw_index.get(raw_filename.lower())
        if raw_path and os.path.exists(raw_path):
            return raw_path
        raw_path = os.path.join(DOWNLOAD_DIR, raw_filename)
        if os.path.exists(raw_path):
            return raw_path
    if comic and issue is not None:
        key = (utils.normalize_comic_name(comic), utils.normalize_issue(issue))
        entries = named_index.get(key, [])
        if year_range is not None:
            low, high = year_range
            for y, p in entries:
                if y is not None and low <= y <= high and os.path.exists(p):
                    return p
            for y, p in entries:
                if y is None and os.path.exists(p):
                    return p
            return None
        if year and year != "Unknown":
            target = int(year) if str(year).isdigit() else None
            for y, p in entries:
                if y == target and os.path.exists(p):
                    return p
            for y, p in entries:
                if y is None and os.path.exists(p):
                    return p
            return None
        for _, p in entries:
            if os.path.exists(p):
                return p
    return None


def rename_file(path, comic, issue, year):
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".cbz", ".cbr"):
        ext = ".cbz"
    new_name = f"{comic} #{utils.normalize_issue(issue)} ({year}){ext}"
    new_path = os.path.join(DOWNLOAD_DIR, new_name)
    os.replace(path, new_path)
    return new_path


def choose_result(query):
    page = 1
    while True:
        clear()
        print("Loading results...")
        try:
            results = downloader.search(query, page)
        except requests.RequestException:
            clear()
            print(
                "\nNetwork connection error. Please check your internet connection and try again."
            )
            input("\nPress Enter...")
            return None, None
        clear()
        if not results:
            if page > 1:
                page -= 1
                print("\nNo more pages.")
                input("\nPress Enter...")
                continue
            print("No results found.")
            print(
                "\nTip: If you searched with a combined name (like 'SuperSons' or 'supersons'), try adding spaces (like 'Super Sons')."
            )
            input("\nPress Enter...")
            return None, None
        print(f"Results for '{query}' (page {page})\n")
        displayed = results[:10]
        for i, (title, _) in enumerate(displayed, 1):
            print(f"{i}. {title}")
        print("\nN = next page | P = previous page | B = back")
        choice = input("\nSelect: ").lower().strip()
        if choice == "n":
            page += 1
            continue
        if choice == "p":
            if page > 1:
                page -= 1
            continue
        if choice == "b":
            return None, None
        try:
            index = int(choice) - 1
            if 0 <= index < len(displayed):
                return displayed[index][0], displayed[index][1]
        except Exception:
            pass


def download_issue(query):
    if not query:
        return
    query = utils.preprocess_search_query(query)
    indexes = build_indexes()
    selected_title, post = choose_result(query)
    if not post:
        return
    try:
        dlds_list = downloader.get_download_links(post)
    except requests.RequestException:
        print(
            "\nNetwork connection error. Please check your internet connection and try again."
        )
        input("Press Enter...")
        return
    if not dlds_list:
        print("No download link.")
        input("Press Enter...")
        return

    real_queue = Queue(maxsize=1)

    def resolver():
        real_url = None
        try:
            for dlds in dlds_list:
                try:
                    real_url = downloader.resolve_dlds(dlds)
                except Exception as e:
                    err_msg = (
                        f"\n[Error] Link resolution failed: {e}\n"
                        f"If this issue persists, please submit an issue at:\n"
                        f"https://github.com/moistfella/comic-book-downloader/issues"
                    )
                    print(utils.sanitize_text(err_msg))
                    try:
                        with open("error.log", "a", encoding="utf-8") as f:
                            f.write(
                                utils.sanitize_text(
                                    f"--- ERROR: {e} ---\n{traceback.format_exc()}\n"
                                )
                            )
                    except Exception:
                        pass
                if real_url:
                    break
        finally:
            real_queue.put(real_url)

    threading.Thread(target=resolver, daemon=True).start()

    clear()
    print(f"Downloading: {selected_title}...\n")

    url = real_queue.get()
    if not url:
        print("Failed resolving download link.")
        input("Press Enter...")
        return

    raw_filename = re.sub(r'[:*?"<>|]', "", unquote(url.split("/")[-1]))
    if not raw_filename.endswith((".cbz", ".cbr")):
        raw_filename += ".cbz"
    parsed_comic, parsed_issue, parsed_year = utils.parse_comic_filename(raw_filename)
    if parsed_year == "Unknown":
        parsed_year = utils.extract_year(selected_title) or "Unknown"

    print("Checking existing files...\n")
    existing = find_existing(
        indexes,
        raw_filename=raw_filename,
        comic=parsed_comic,
        issue=parsed_issue,
        year=parsed_year,
    )
    if existing:
        print(f"Found: {os.path.basename(existing)}")
        input("\nPress Enter...")
        clear()
        return

    clear()
    try:
        path = downloader.download(url, DOWNLOAD_DIR)
    except requests.RequestException:
        print(
            "\n[Error] Failed to download file. Please check your network connection and try again."
        )
        input("\nPress Enter...")
        return
    add_file_to_indexes(indexes, path)

    clear()
    print(f"Downloaded {os.path.basename(path)}\n")

    rename = input("Rename downloaded file? (y/n): ").lower()
    if rename == "y":
        parsed_vol = utils.parse_volume_filename(os.path.basename(path))
        if parsed_vol:
            series, vol_num, subtitle, year = parsed_vol
            if year == "Unknown":
                year = utils.extract_year(selected_title) or "Unknown"
            new_name = utils.format_volume_name(
                series, vol_num, subtitle, year, os.path.splitext(path)[1]
            )
            new_path = os.path.join(DOWNLOAD_DIR, new_name)
            remove_file_from_indexes(indexes, path)
            os.replace(path, new_path)
            path = new_path
            add_file_to_indexes(indexes, path)
        else:
            comic, issue, year = utils.parse_comic_filename(os.path.basename(path))
            if year == "Unknown":
                year = utils.extract_year(selected_title) or "Unknown"
            if comic:
                remove_file_from_indexes(indexes, path)
                path = rename_file(path, comic, issue, year)
                add_file_to_indexes(indexes, path)

    input("\nDownload complete.\n\nPress Enter...")


def year_window_for_issue(run, issue_num):
    y = run["issues"].get(issue_num)
    if y is not None:
        return (y, y)
    min_y = run["start_year"] or run["end_year"]
    max_y = run["end_year"] or run["start_year"]
    if min_y is None:
        return None
    nums = sorted(run["issues"])
    if not nums:
        return (min_y - 1, max_y + 1)
    min_iss, max_iss = nums[0], nums[-1]
    lower = (
        max(1930, min_y - ((min_iss - issue_num) // 6 + 2))
        if issue_num < min_iss
        else min_y - 1
    )
    upper = (
        max_y + ((issue_num - max_iss) // 6 + 2) if issue_num > max_iss else max_y + 1
    )
    return (lower, upper)


def group_series(results, query, ignore_packs=True):
    by_series = {}
    for title, url in results:
        if utils.parse_volume_filename(title):
            continue
        comic, issue, year = utils.parse_comic_filename(
            title, ignore_packs=ignore_packs
        )
        if not comic or not issue or not str(issue).isdigit():
            continue
        norm = utils.normalize_comic_name(comic)
        if not norm:
            continue
        year_int = int(year) if year and str(year).isdigit() else None
        by_series.setdefault(norm, []).append((comic, int(issue), year_int, url))

    def add_to_run(run, obs):
        _, iss, y, url = obs
        run["issues"][iss] = y
        run["urls"][iss] = url
        if y is not None:
            run["start_year"] = (
                y if run["start_year"] is None else min(run["start_year"], y)
            )
            run["end_year"] = y if run["end_year"] is None else max(run["end_year"], y)

    all_runs = []
    for obs_list in by_series.values():
        seen = set()
        dated = []
        undated = []
        for obs in obs_list:
            pair = (obs[1], obs[2])
            if pair in seen:
                continue
            seen.add(pair)
            (dated if obs[2] is not None else undated).append(obs)
        dated.sort(key=lambda o: (o[2], o[1]))
        undated.sort(key=lambda o: o[1])

        runs = []
        for obs in dated:
            comic, iss, y, url = obs
            compatible = []
            for run in runs:
                if iss in run["issues"]:
                    continue
                year_gap = y - run["end_year"]
                if year_gap == 0:
                    compatible.append(run)
                    continue
                issue_gap = iss - max(run["issues"])
                if (year_gap == 1 and issue_gap >= -2) or (
                    year_gap >= 2 and issue_gap > 0
                ):
                    if year_gap <= max(5, (max(issue_gap, 0) // 2) + 4):
                        compatible.append(run)
            if compatible:
                best = min(
                    compatible,
                    key=lambda r: (y - r["end_year"], abs(iss - max(r["issues"]))),
                )
                add_to_run(best, obs)
            else:
                runs.append(
                    {
                        "name": comic,
                        "start_year": y,
                        "end_year": y,
                        "issues": {iss: y},
                        "urls": {iss: url},
                    }
                )

        for obs in undated:
            comic, iss, _, url = obs
            target = next(
                (
                    r
                    for r in sorted(
                        runs, key=lambda r: r["end_year"] or -9999, reverse=True
                    )
                    if iss not in r["issues"]
                ),
                None,
            )
            if target:
                add_to_run(target, obs)
            else:
                runs.append(
                    {
                        "name": comic,
                        "start_year": None,
                        "end_year": None,
                        "issues": {iss: None},
                        "urls": {iss: url},
                    }
                )

        all_runs.extend(runs)

    query_norm = utils.normalize_comic_name(query)

    def get_sort_score(data):
        name_norm = utils.normalize_comic_name(data["name"])
        if name_norm == query_norm:
            bucket = 0
        elif name_norm.startswith(query_norm):
            bucket = 1
        else:
            bucket = 2
        return (
            bucket,
            len(name_norm),
            -(data["end_year"] or -9999),
            data["name"].lower(),
        )

    return sorted(all_runs, key=get_sort_score)


def download_series(query):
    if not query:
        return
    query = utils.preprocess_search_query(query)
    ignore_packs = utils.load_config().get("ignore_packs", True)
    indexes = build_indexes()
    clear()
    print("Searching and grouping series...")

    collected = []
    seen_urls = set()
    scanned_pages = 0
    has_more = True

    def scan_pages(start_page, end_page):
        nonlocal scanned_pages, has_more
        for page in range(start_page, end_page + 1):
            results = downloader.search(query, page)
            if not results:
                has_more = False
                break
            for title, url in results:
                if url not in seen_urls:
                    seen_urls.add(url)
                    collected.append((title, url))
            scanned_pages = page
            if len(results) < 10:
                has_more = False
                break

    try:
        scan_pages(1, 6)
    except requests.RequestException:
        print(
            "\nNetwork connection error. Please check your internet connection and try again."
        )
        input("Press Enter...")
        return

    if not collected:
        print("No series found.")
        print(
            "\nTip: If you searched with a combined name (like 'SuperSons' or 'supersons'), try adding spaces (like 'Super Sons')."
        )
        input("Press Enter...")
        return

    while True:
        group_list = group_series(collected, query, ignore_packs=ignore_packs)
        clear()
        if not group_list and not has_more:
            print("No series with downloadable issues found.")
            input("Press Enter...")
            return

        if group_list:
            print(f"Select a series to download (pages 1-{scanned_pages}):\n")
            for i, data in enumerate(group_list, 1):
                start_y, end_y = data["start_year"], data["end_year"]
                if start_y and end_y and start_y != end_y:
                    year_str = f" ({start_y}-{end_y})"
                elif start_y or end_y:
                    year_str = f" ({start_y or end_y})"
                else:
                    year_str = ""
                issues = sorted(data["issues"])
                print(
                    f"{i}. {data['name']}{year_str} ({len(issues)} issues (#{issues[0]}-{issues[-1]}))"
                )
        else:
            print(f"No downloadable issues found in pages 1-{scanned_pages}.")

        if has_more:
            print(
                f"\nM = scan deeper (pages {scanned_pages + 1}-{scanned_pages + 6}) | B = back"
            )
        else:
            print("\nB = back")

        choice = input("\nSelect: ").lower().strip()
        if choice == "b":
            return
        if choice == "m" and has_more:
            clear()
            print(f"Scanning pages {scanned_pages + 1}-{scanned_pages + 6}...")
            try:
                scan_pages(scanned_pages + 1, scanned_pages + 6)
            except requests.RequestException:
                print(
                    "\nNetwork connection error. Please check your internet connection and try again."
                )
                input("Press Enter...")
            continue
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(group_list):
                selected_series = group_list[idx]
                break
        except Exception:
            pass
        print("Invalid selection.")
        input("Press Enter...")

    comic = selected_series["name"]
    rng = input(f"\nIssue range for '{comic}' (example 1-10): ").strip()
    if not re.fullmatch(r"[0-9]+-[0-9]+", rng):
        print("Invalid range.")
        input("Press Enter...")
        return
    start, end = map(int, rng.split("-"))
    if start > end:
        print("Start issue cannot be greater than end issue.")
        input("Press Enter...")
        return

    next_issue_queue = Queue(maxsize=1)
    downloaded_files = []
    fallback_year = selected_series["end_year"] or selected_series["start_year"]
    last_year = str(fallback_year) if fallback_year else None
    existing_files = []

    def resolver():
        items_sent = 0
        try:
            for issue in range(start, end + 1):
                issue_y = selected_series["issues"].get(issue)
                issue_year = str(issue_y) if issue_y is not None else None
                year_window = year_window_for_issue(selected_series, issue)
                existing = find_existing(
                    indexes,
                    comic=comic,
                    issue=issue,
                    year=issue_year,
                    year_range=year_window,
                )
                if existing:
                    existing_files.append((issue, existing))
                    next_issue_queue.put(("EXISTS", issue, existing))
                    items_sent += 1
                    continue
                post = selected_series["urls"].get(issue)
                if not post:
                    for page in range(1, 6):
                        try:
                            results = downloader.search(f"{comic} #{issue}", page)
                        except requests.RequestException:
                            results = []
                        post = utils.find_exact_issue(
                            results,
                            comic,
                            issue,
                            ignore_packs=ignore_packs,
                            year=issue_year,
                            year_range=year_window,
                        )
                        if post:
                            break
                if not post:
                    next_issue_queue.put((None, issue, None))
                    items_sent += 1
                    continue
                try:
                    dlds_list = downloader.get_download_links(post)
                except requests.RequestException:
                    dlds_list = []
                real = None
                for dlds in dlds_list:
                    try:
                        real = downloader.resolve_dlds(dlds)
                    except Exception as e:
                        err_msg = (
                            f"\n[Error] Link resolution failed: {e}\n"
                            f"If this issue persists, please submit an issue at:\n"
                            f"https://github.com/moistfella/comic-book-downloader/issues"
                        )
                        print(utils.sanitize_text(err_msg))
                        try:
                            with open("error.log", "a", encoding="utf-8") as f:
                                f.write(
                                    utils.sanitize_text(
                                        f"--- ERROR: {e} ---\n{traceback.format_exc()}\n"
                                    )
                                )
                        except Exception:
                            pass
                    if real:
                        break
                if not real:
                    next_issue_queue.put((None, issue, None))
                    items_sent += 1
                    continue
                raw_filename = re.sub(r'[:*?"<>|]', "", unquote(real.split("/")[-1]))
                if not raw_filename.endswith((".cbz", ".cbr")):
                    raw_filename += ".cbz"
                parsed_comic, parsed_issue, parsed_year = utils.parse_comic_filename(
                    raw_filename, ignore_packs=ignore_packs
                )
                existing = find_existing(
                    indexes,
                    raw_filename=raw_filename,
                    comic=parsed_comic,
                    issue=parsed_issue,
                    year=parsed_year if parsed_year != "Unknown" else issue_year,
                    year_range=year_window,
                )
                if existing:
                    existing_files.append((issue, existing))
                    next_issue_queue.put(("EXISTS", issue, existing))
                    items_sent += 1
                    continue
                next_issue_queue.put((real, issue, None))
                items_sent += 1
        finally:
            expected = end - start + 1
            while items_sent < expected:
                try:
                    next_issue_queue.put((None, start + items_sent, None))
                except Exception:
                    pass
                items_sent += 1

    threading.Thread(target=resolver, daemon=True).start()

    for _ in range(start, end + 1):
        url, issue, extra = next_issue_queue.get()

        if url == "EXISTS":
            clear()
            print("Already downloaded:\n")
            for i, (iss, path) in enumerate(existing_files, 1):
                print(f"{i}. Issue #{iss} - {os.path.basename(path)}")
            continue

        clear()
        print("Downloaded Issues:")
        for i, path in enumerate(downloaded_files, start=1):
            print(f"{i}. {os.path.basename(path)}")

        if not url:
            print(f"\nIssue #{issue} not found or failed to resolve.\n")
            continue

        print(f"\nDownloading issue #{issue}...")
        try:
            path = downloader.download(url, DOWNLOAD_DIR)
        except requests.RequestException:
            print(
                f"\n[Error] Failed to download issue #{issue}. Please check your network connection and try again."
            )
            continue
        downloaded_files.append(path)
        add_file_to_indexes(indexes, path)

        year = utils.extract_year(os.path.basename(path))
        if year:
            last_year = year

    clear()
    if len(downloaded_files) == 0:
        print("No issues downloaded.")
        input("Press Enter...")
        return

    print("All downloaded issues:")
    for i, path in enumerate(downloaded_files, start=1):
        print(f"{i}. {os.path.basename(path)}")

    rename = input("\nRename all downloaded files? (y/n): ").lower()
    if rename == "y":
        for i, path in enumerate(downloaded_files):
            parsed_vol = utils.parse_volume_filename(os.path.basename(path))
            if parsed_vol:
                series, vol_num, subtitle, year = parsed_vol
                if year == "Unknown":
                    year = (
                        utils.extract_year(os.path.basename(path))
                        or last_year
                        or "Unknown"
                    )
                new_name = utils.format_volume_name(
                    series, vol_num, subtitle, year, os.path.splitext(path)[1]
                )
                new_path = os.path.join(DOWNLOAD_DIR, new_name)
                remove_file_from_indexes(indexes, path)
                os.replace(path, new_path)
                downloaded_files[i] = new_path
                add_file_to_indexes(indexes, new_path)
            else:
                comic_name, issue_num, year = utils.parse_comic_filename(
                    os.path.basename(path), ignore_packs=ignore_packs
                )
                if year == "Unknown":
                    issue_y = (
                        selected_series["issues"].get(int(issue_num))
                        if issue_num and str(issue_num).isdigit()
                        else None
                    )
                    year = (
                        utils.extract_year(os.path.basename(path))
                        or (str(issue_y) if issue_y else None)
                        or last_year
                        or "Unknown"
                    )
                if comic_name:
                    remove_file_from_indexes(indexes, path)
                    new_path = rename_file(path, comic_name, issue_num, year)
                    downloaded_files[i] = new_path
                    add_file_to_indexes(indexes, new_path)

    input("\nSeries complete.\n\nPress Enter...")


def show_settings():
    while True:
        clear()
        config = utils.load_config()
        status = "Enabled" if config.get("check_updates", True) else "Disabled"
        packs_status = "Enabled" if config.get("ignore_packs", True) else "Disabled"
        print("Settings\n")
        print(f"1. Check for updates on startup: {status}")
        print(f"2. Ignore multi-issue packs: {packs_status}")
        print("\nB = Back to main menu")
        choice = input("\nChoice: ").strip().lower()
        if choice == "1":
            config["check_updates"] = not config.get("check_updates", True)
            utils.save_config(config)
        elif choice == "2":
            config["ignore_packs"] = not config.get("ignore_packs", True)
            utils.save_config(config)
        elif choice == "b":
            break


update_available = False


def check_updates_worker():
    global update_available
    config = utils.load_config()
    if not config.get("check_updates", True):
        return
    if utils.check_for_updates():
        update_available = True


def main():
    skipped_update = False
    try:
        while True:
            clear()
            print("Welcome\nPress Ctrl+C at any time to exit")
            if update_available:
                if not skipped_update:
                    ans = (
                        input(
                            "\n* A new update is available! Would you like to update now? (y/n): "
                        )
                        .strip()
                        .lower()
                    )
                    if ans == "y":
                        cmd = (
                            ["cmd.exe", "/c", "update-windows.bat"]
                            if os.name == "nt"
                            else ["bash", "update-linux.sh"]
                        )
                        subprocess.run(cmd)
                        os.execl(sys.executable, sys.executable, *sys.argv)
                    else:
                        skipped_update = True
                        clear()
                        print("Welcome\nPress Ctrl+C at any time to exit")
                if os.name == "nt":
                    print(
                        "\n* A new update is available! Run update-windows.bat to update."
                    )
                else:
                    print(
                        "\n* A new update is available! Run update-linux.sh to update."
                    )
            option = input(
                "\nWhat are you looking for?\n1. Search comic\n2. Search Series\n\nChoice (1/2): "
            ).strip()
            if not option or option not in ("1", "2", "0"):
                print("Invalid choice. Must be either option 1 or 2.")
                input("Press Enter to continue...")
                continue
            if option == "1":
                comic = input(
                    "\nWhat is the name of the comic you want to download?: "
                ).strip()
                if not comic:
                    continue
                download_issue(comic)
            elif option == "2":
                comic = input(
                    "\nWhat is the name of the comic series you want to download?: "
                ).strip()
                if not comic:
                    continue
                download_series(comic)
            elif option == "0":
                show_settings()
    except KeyboardInterrupt:
        print("\n\nExiting...")


if __name__ == "__main__":
    updater_thread = threading.Thread(target=check_updates_worker, daemon=True)
    updater_thread.start()
    updater_thread.join(timeout=1.0)
    main()
