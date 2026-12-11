#!/usr/bin/env python3
# vim: ts=4:sw=4:expandtab

# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2025 to 2026 Andrew Ziem.
#
# This work is licensed under the terms of the GNU GPL, version 3 or
# later.  See the COPYING file in the top-level directory.

"""Summarize translation changes in HTML for release notes.

Requires Babel and polib (`python3 -m pip install Babel polib`).
"""

from __future__ import annotations

import argparse
import html
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from babel import Locale, UnknownLocaleError
from polib import pofile


WEBLATE_URL_TEMPLATE = 'https://hosted.weblate.org/projects/bleachbit/main/%s/'
RELEASE_NOTE_NAMES = {
    'kab': 'Kabyle (Tazwawt)',
    'zh_CN': 'Simplified Chinese',
    'zh_TW': 'Traditional Chinese',
}

# Matches a bare version number like "6.0.0" or "6.0.2" (no leading "v", no
# non-digits) that the bleachbit repository tags as "v6.0.0".
BARE_VERSION_PATTERN = re.compile(r'^\d+\.\d+(\.\d+)?$')


def normalize_commit_range(commit_range: str) -> str:
    """Normalize a commit range by prepending ``v`` to bare version numbers.

    The bleachbit repository tags releases as ``v6.0.0`` rather than
    ``6.0.0``.  This lets users pass either form (e.g. ``6.0.0..6.0.2`` or
    ``v6.0.0..v6.0.2``) by auto-prefixing any bare version endpoint with
    ``v``.  Non-version endpoints (commit hashes, branch names, HEAD, etc.)
    are left untouched.

    Args:
        commit_range: Git commit range (e.g., '6.0.0..6.0.2', 'v5.0.0...v5.0.2')

    Returns:
        Normalized commit range with bare versions prefixed by ``v``
    """
    # Split on either '..' or '...', preserving the separator.
    for sep in ('...', '..'):
        if sep in commit_range:
            start, _, end = commit_range.partition(sep)
            if BARE_VERSION_PATTERN.match(start):
                start = 'v' + start
            if BARE_VERSION_PATTERN.match(end):
                end = 'v' + end
            return f'{start}{sep}{end}'
    # No separator: treat the whole thing as a single ref.
    if BARE_VERSION_PATTERN.match(commit_range):
        return 'v' + commit_range
    return commit_range


def git_output(repo_path: Path, *args: str) -> str:
    """Run Git in the translation repository and return its output."""
    return subprocess.run(
        ['git', *args], cwd=repo_path, capture_output=True,
        encoding='utf-8', check=True
    ).stdout


def comparison_refs(repo_path: Path, commit_range: str) -> tuple[str, str | None]:
    """Resolve the same snapshots Git diff uses, including the merge base."""
    start, sep, end = normalize_commit_range(commit_range).partition('...')
    if not sep:
        start, sep, end = start.partition('..')

    start = git_output(repo_path, 'rev-parse', '--verify', '--end-of-options',
                       f'{start or "HEAD"}^{{commit}}').strip()
    if not sep:
        return start, None

    end = git_output(repo_path, 'rev-parse', '--verify', '--end-of-options',
                     f'{end or "HEAD"}^{{commit}}').strip()
    if sep == '...':
        start = git_output(repo_path, 'merge-base', start, end).strip()
    return start, end


def translated_messages(catalog: str) -> dict:
    """Map translated messages by context and source text to their translations."""
    return {
        (entry.msgctxt, entry.msgid): (entry.msgstr, entry.msgstr_plural)
        for entry in pofile(catalog).translated_entries()
    }


def read_catalog(repo_path: Path, ref: str | None, filename: str) -> dict:
    """Read translated messages from a committed catalog or the worktree."""
    if ref is None:
        catalog = (repo_path / filename).read_text(encoding='utf-8')
    else:
        catalog = git_output(repo_path, 'show', f'{ref}:{filename}')
    try:
        return translated_messages(catalog)
    except OSError as error:
        raise ValueError(f'Cannot parse {filename} at {ref or "the worktree"}: {error}') from error


def get_translation_changes(
    repo_path: Path, commit_range: str
) -> tuple[dict[str, int], dict[str, int]]:
    """Return counts for new and existing languages, respectively."""
    start, end = comparison_refs(repo_path, commit_range)
    refs = [start, end] if end is not None else [start]
    paths = git_output(
        repo_path, 'diff', '--name-status', '--diff-filter=AM', '--no-renames',
        '-z', *refs, '--', ':(glob)po/*.po'
    ).split('\0')[:-1]

    new_languages = {}
    updated_languages = {}
    for status, filename in zip(paths[::2], paths[1::2]):
        after = read_catalog(repo_path, end, filename)
        before = {} if status == 'A' else read_catalog(repo_path, start, filename)
        count = sum(before.get(key) != translation for key, translation in after.items())
        if count:
            locale = Path(filename).stem
            changes = new_languages if status == 'A' else updated_languages
            changes[locale] = count

    return new_languages, updated_languages


def language_link(locale: str) -> str:
    """Link the language's English display name to its Weblate page."""
    name = RELEASE_NOTE_NAMES.get(locale)
    if name is None:
        try:
            name = Locale.parse(locale).english_name or locale
        except (UnknownLocaleError, ValueError):
            name = locale
    url = WEBLATE_URL_TEMPLATE % quote(locale, safe='')
    return f'<a href="{url}">{html.escape(name)}</a>'


def join_names(names: list[str]) -> str:
    """Join a list of names in English prose."""
    if len(names) < 3:
        return ' and '.join(names)
    return f"{', '.join(names[:-1])}, and {names[-1]}"


def with_count(locale: str, count: int) -> str:
    """Format a linked language name and its translation count."""
    return f'{language_link(locale)} ({count:,})'


def string_count(count: int) -> str:
    """Format the count and unit for a set of translated messages."""
    unit = 'string' if count == 1 else 'strings'
    return f'{count:,} {unit}'


def format_summary(new_languages: dict[str, int], updated_languages: dict[str, int]) -> str:
    """Format a release-note paragraph with new languages first."""
    sentences = []
    if len(new_languages) == 1:
        locale, count = next(iter(new_languages.items()))
        sentences.append(f'Added the {language_link(locale)} translation ({string_count(count)}).')
    elif new_languages:
        names = [
            f'{language_link(locale)} ({string_count(count)})'
            for locale, count in sorted(new_languages.items())
        ]
        sentences.append(f'Added translations for {join_names(names)}.')

    if updated_languages:
        total = string_count(sum(updated_languages.values()))
        if len(updated_languages) == 1:
            locale = next(iter(updated_languages))
            sentences.append(f'Updated {total} in the {language_link(locale)} translation.')
        else:
            others = ' other' if new_languages else ''
            sentences.append(f'Updated {total} across {len(updated_languages)}{others} languages.')
            ranked = sorted(updated_languages.items(), key=lambda item: (-item[1], item[0]))
            names = [with_count(locale, count) for locale, count in ranked[:3]]
            sentences.append(f'The largest updates were in {join_names(names)}.')

    if not sentences:
        return 'No translation changes found in this range.'
    return f'<p>{" ".join(sentences)}</p>'


def main() -> None:
    """Summarize a Git range for the release notes."""
    parser = argparse.ArgumentParser(
        description='Summarize translation changes in HTML for release notes'
    )
    parser.add_argument(
        'commit_range',
        help='Git commit range (e.g., 6.0.0..6.0.2 or v5.0.0...v5.0.2). '
             'Bare version numbers are auto-prefixed with "v".'
    )
    parser.add_argument('--repo-path', required=True, type=Path,
                        help='Path to the BleachBit repository')
    args = parser.parse_args()

    try:
        new_languages, updated_languages = get_translation_changes(
            args.repo_path.expanduser(), args.commit_range
        )
    except subprocess.CalledProcessError as error:
        parser.exit(1, f'{error.stderr.strip() or error}\n')
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    print(format_summary(new_languages, updated_languages))


class TestSummarizeTranslationChanges(unittest.TestCase):
    """Test catalog comparisons and release-note formatting."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo_path = Path(tempfile.mkdtemp(prefix='bleachbit-test-'))
        cls.addClassCleanup(shutil.rmtree, cls.repo_path)

        git_output(cls.repo_path, 'init', '-b', 'main')
        git_output(cls.repo_path, 'config', 'user.name', 'Test User')
        git_output(cls.repo_path, 'config', 'user.email', 'test@example.com')
        git_output(cls.repo_path, 'config', 'commit.gpgsign', 'false')

        po_dir = cls.repo_path / 'po'
        po_dir.mkdir()
        original = r"""
msgid ""
msgstr ""
"Project-Id-Version: Old\n"

msgctxt "verb"
msgid "Clean"
msgstr "Reinigen"

msgctxt "adjective"
msgid "Clean"
msgstr "Sauber"

msgid "Welcome"
msgstr ""
"Hallo"
" Welt"

msgid "%d file"
msgid_plural "%d files"
msgstr[0] "%d Datei"
msgstr[1] "%d Dateien"

#, fuzzy
msgid "Approve"
msgstr "Bestätigen"

#, fuzzy
msgid "Review"
msgstr "Prüfen"

#~ msgid "Legacy"
#~ msgstr "Alt"
"""
        def write(name, content):
            (po_dir / name).write_text(content, encoding='utf-8')

        write('de.po', original)
        write('fr.po', 'msgid "Welcome"\nmsgstr "Bonjour tout le monde"\n')
        write('tr.po', 'msgid "Welcome"\nmsgstr "Hoş geldiniz"\n')
        git_output(cls.repo_path, 'add', 'po')
        git_output(cls.repo_path, 'commit', '-m', 'Add initial translations')
        git_output(cls.repo_path, 'tag', 'v5.0.0')

        updated = (original
                   .replace('Version: Old', 'Version: New')
                   .replace('Reinigen', 'Säubern')
                   .replace(' Welt"', ' zusammen"')
                   .replace('%d Datei', '%d bereinigte Datei')
                   .replace('#, fuzzy\nmsgid "Approve"', 'msgid "Approve"')
                   .replace('Prüfen', 'Überprüfen')
                   .replace('#~ msgstr "Alt"', '#~ msgstr "Veraltet"'))
        write('de.po', updated)
        write('fr.po', 'msgid "Welcome"\nmsgstr ""\n"Bonjour tout "\n"le monde"\n')
        write('kab.po', 'msgid "Welcome"\nmsgstr "Ansuf"\n')
        write('eo.po', 'msgid "Welcome"\nmsgstr ""\n')
        (po_dir / 'tr.po').unlink()
        git_output(cls.repo_path, 'add', 'po')
        git_output(cls.repo_path, 'commit', '-m', 'Update translations')
        git_output(cls.repo_path, 'tag', 'v5.0.1')

        git_output(cls.repo_path, 'checkout', '-b', 'diverged', 'v5.0.0')
        write('kab.po', 'msgid "Welcome"\nmsgstr "Ansuf"\n')
        git_output(cls.repo_path, 'add', 'po/kab.po')
        git_output(cls.repo_path, 'commit', '-m', 'Add Kabyle on another branch')
        git_output(cls.repo_path, 'checkout', 'main')

    def test_count_translation_changes(self) -> None:
        """Count multiline, plural, and context-specific edits once per message."""
        self.assertEqual(
            get_translation_changes(self.repo_path, '5.0.0..5.0.1'),
            ({'kab': 1}, {'de': 4}),
        )

    def test_three_dot_range_uses_merge_base(self) -> None:
        """Classify new catalogs using the same baseline as the comparison."""
        self.assertEqual(
            get_translation_changes(self.repo_path, 'diverged...v5.0.1'),
            ({'kab': 1}, {'de': 4}),
        )

    def test_single_ref_uses_worktree(self) -> None:
        """Include uncommitted translation changes when given one ref."""
        filename = self.repo_path / 'po/fr.po'
        original = filename.read_text(encoding='utf-8')
        self.addCleanup(filename.write_text, original, encoding='utf-8')
        filename.write_text('msgid "Welcome"\nmsgstr "Bienvenue"\n', encoding='utf-8')
        self.assertEqual(get_translation_changes(self.repo_path, 'v5.0.1'), ({}, {'fr': 1}))

    def test_normalize_commit_range(self) -> None:
        """Allow bare release versions alongside arbitrary Git refs."""
        self.assertEqual(normalize_commit_range('6.0.0...6.0.2'), 'v6.0.0...v6.0.2')
        self.assertEqual(normalize_commit_range('v6.0.0..v6.0.2'), 'v6.0.0..v6.0.2')
        self.assertEqual(normalize_commit_range('HEAD..main'), 'HEAD..main')
        self.assertEqual(normalize_commit_range('6.0.0'), 'v6.0.0')

    def test_format_summary(self) -> None:
        """Lead with the new language and rank existing updates by count."""
        summary = format_summary({'kab': 439}, {'zh_TW': 35, 'ro': 1000})
        self.assertTrue(summary.startswith(
            '<p>Added the <a href="https://hosted.weblate.org/projects/bleachbit/main/kab/">'
            'Kabyle (Tazwawt)</a> translation (439 strings). '
            'Updated 1,035 strings across 2 other languages. '
        ))
        self.assertLess(
            summary.index('Romanian</a> (1,000)'),
            summary.index('Traditional Chinese</a> (35)'),
        )
        self.assertTrue(summary.endswith('.</p>'))


if __name__ == '__main__':
    main()
