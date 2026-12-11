#!/usr/bin/env python3
# vim: ts=4:sw=4:expandtab

"""
Copyright (C) 2014-2026 by Andrew Ziem.  All rights reserved.
License GPLv3+: GNU GPL version 3 or later <http://gnu.org/licenses/gpl.html>.
This is free software: you are free to change and redistribute it.
There is NO WARRANTY, to the extent permitted by law.

Verify the online update notification system returns the right version numbers
"""

import os
import sys
import time
import requests

dir_bb_root = os.path.abspath('../bleachbit')
os.chdir(dir_bb_root)
sys.path.append(dir_bb_root)

import bleachbit  # noqa: E402
import bleachbit.Update  # noqa: E402

LATEST_STABLE = '6.0.6'
LATEST_BETA = '6.0.7 (beta)'
LEGACY_WINDOWS = '4.7.0'  # version of BleachBit for legacy Windows
# tuple in the format
# (current version sent, version returned 1, version returned 2)
TESTS = \
    (('3.0', LATEST_STABLE, None),
     ('4.0.0', LATEST_STABLE, None),
     ('4.4.2', LATEST_STABLE, None),
     ('4.6.2', LATEST_STABLE, None),
     ('5.0.0', LATEST_STABLE, None),
     ('5.0.2', LATEST_STABLE, None),
     ('5.1.0', LATEST_STABLE, LATEST_BETA),
     ('5.1.1', LATEST_STABLE, LATEST_BETA),
     ('5.1.2', LATEST_STABLE, LATEST_BETA),
     ('6.0.0', LATEST_STABLE, None),
     ('6.0.1', LATEST_STABLE, LATEST_BETA),
     ('6.0.2', LATEST_STABLE, None),
     ('6.0.3', LATEST_STABLE, LATEST_BETA),
     ('6.0.4', LATEST_STABLE, None),
     ('6.0.5', LATEST_STABLE, LATEST_BETA),
     ('6.0.6', LATEST_BETA, None),
     ('6.0.7', None, None))

TESTS_WITHOUT_BETA = (
    ('6.0.5', LATEST_STABLE, None),
    ('6.0.6', None, None),
)


def do_test(app_version, version1_expected, version2_expected,
            base_url=bleachbit.base_url, os_version=None, *, check_beta=True):
    """Do a single test

    Args:
        os_version: Optional tuple (os_name, os_version) to override _get_os_name_version()
                   e.g., ('Windows', '6.0') for Windows Vista testing
    """
    assert isinstance(base_url, str)
    assert base_url.startswith('http')

    # Apply OS version override if provided
    if os_version:
        original_get_os = bleachbit.Network._get_os_name_version
        bleachbit.Network._get_os_name_version = lambda: os_version

    try:
        print('\n', '*' * 10, f'{app_version} (check_beta={check_beta})')
        bleachbit.APP_VERSION = app_version
        # Bypass cohort throttling while still applying the stable and beta
        # eligibility rules for this client.
        bleachbit.update_check_url = f'{base_url}/update/{bleachbit.APP_VERSION}?force_update=1'

        v1e = version1_expected  # e=expected
        v2e = version2_expected

        start_time = time.time()
        cu = bleachbit.Update.check_updates(check_beta, False, None, None)
        elapsed_time_ms = (time.time() - start_time) * 1000

        print(f'returned={cu}, time={elapsed_time_ms:.2f}ms')

        if cu is None:
            print(f'ERROR: update check failed for version {app_version}')
            return elapsed_time_ms, False

        test_success = True
        if not cu:
            v1r = None  # r=returned
            v2r = None
        else:
            if cu[0]:
                v1r = cu[0][0]
            else:
                v1r = None
            if len(cu) > 1:
                v2r = cu[1][0]
            else:
                v2r = None
        if not v1e == v1r:
            print(
                f'ERROR: sent version {app_version}, expected v1={v1e}, returned v1={v1r}')
            test_success = False
        if not v2e == v2r:
            print(
                f'ERROR: sent version {app_version}, expected v2={v2e}, returned v2={v2r}')
            test_success = False

        return elapsed_time_ms, test_success
    finally:
        # Restore original function if it was overridden
        if os_version:
            bleachbit.Network._get_os_name_version = original_get_os


def main():
    """Main function"""
    base_url = bleachbit.base_url
    if len(sys.argv) > 1:
        base_url = sys.argv[1]

    times_ms = []
    test_count = 0
    success_count = 0
    error_count = 0

    for check_beta, cases in ((True, TESTS), (False, TESTS_WITHOUT_BETA)):
        for app_version, version1_expected, version2_expected in cases:
            elapsed_time_ms, test_success = do_test(
                app_version, version1_expected, version2_expected, base_url,
                check_beta=check_beta)
            test_count += 1
            times_ms.append(elapsed_time_ms)
            if test_success:
                success_count += 1
            else:
                error_count += 1

    # Windows 6.0 (Vista) specific tests
    # Users on old Windows should be offered the legacy version.
    elapsed_time_ms, test_success = do_test(
        '4.6.0', LEGACY_WINDOWS, None, base_url, os_version=('Windows', '6.0'))
    test_count += 1
    times_ms.append(elapsed_time_ms)
    if test_success:
        success_count += 1
    else:
        error_count += 1

    elapsed_time_ms, test_success = do_test(
        '4.6.2', LEGACY_WINDOWS, None, base_url, os_version=('Windows', '6.0'))
    test_count += 1
    times_ms.append(elapsed_time_ms)
    if test_success:
        success_count += 1
    else:
        error_count += 1

    # Windows 6.0 on 4.7.0 should *not* be offered an update.
    elapsed_time_ms, test_success = do_test(
        '4.7.0', None, None, base_url, os_version=('Windows', '6.0'))
    test_count += 1
    times_ms.append(elapsed_time_ms)
    if test_success:
        success_count += 1
    else:
        error_count += 1

    # Test 1: root URL (/) should return HTTP 200 with HTML content
    try:
        root_url = base_url
        r = requests.get(root_url, timeout=10)
        if r.status_code != 200:
            print(f"ERROR: GET {root_url} returned {r.status_code}, expected 200")
            error_count += 1
        elif '<html>' not in r.text.lower():
            print(f"ERROR: GET {root_url} returned 200 but response does not contain '<html>'")
            error_count += 1
        else:
            print(f"Root URL test passed: {root_url} -> {r.status_code} with HTML content")
            success_count += 1
        test_count += 1
    except requests.RequestException as e:
        print(f"ERROR: Root URL test raised exception: {e}")
        error_count += 1
        test_count += 1

    # Test 2: /help/{LATEST_STABLE} should return a redirect
    try:
        help_url = f"{base_url}/help/{LATEST_STABLE}"
        r = requests.get(help_url, timeout=10, allow_redirects=False)
        if r.status_code not in (301, 302, 303, 307, 308):
            print(f"ERROR: GET {help_url} returned {r.status_code}, expected redirect (3xx)")
            error_count += 1
        else:
            print(f"Help URL test passed: {help_url} -> {r.status_code} (redirect)")
            success_count += 1
        test_count += 1
    except requests.RequestException as e:
        print(f"ERROR: Help URL test raised exception: {e}")
        error_count += 1
        test_count += 1

    # Additional test: invalid path should return HTTP error
    try:
        invalid_url = f"{base_url}/test.html"
        r = requests.get(invalid_url, timeout=10)
        if r.status_code < 400:
            print(f"ERROR: GET {invalid_url} returned {r.status_code}, expected 4xx/5xx")
            error_count += 1
        else:
            print(f"Invalid path test passed: {invalid_url} -> {r.status_code}")
            success_count += 1
        test_count += 1
    except requests.RequestException as e:
        print(f"ERROR: Invalid path test raised exception: {e}")
        error_count += 1
        test_count += 1

    print(
        f"\nTest summary: {test_count} total, {success_count} successful, {error_count} failed")
    if times_ms:
        min_time = min(times_ms)
        avg_time = sum(times_ms) / len(times_ms)
        max_time = max(times_ms)
        print(
            f"  min/avg/max = {min_time:.2f}/{avg_time:.2f}/{max_time:.2f} ms")
    return 1 if error_count else 0


if __name__ == '__main__':
    sys.exit(main())
