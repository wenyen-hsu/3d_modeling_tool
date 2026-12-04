"""Run the source and browser Open acceptance suites without permitting skips."""

import sys
import unittest


def build_suite():
    import test_open_formats
    import test_open_formats_browser
    import test_v3_reconstructed_api_compat_http

    return unittest.TestSuite(
        unittest.defaultTestLoader.loadTestsFromModule(module)
        for module in (
            test_open_formats,
            test_open_formats_browser,
            test_v3_reconstructed_api_compat_http,
        )
    )


def main():
    suite = build_suite()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        print("Open formats gate does not allow skipped checks.", file=sys.stderr)
    return 0 if result.wasSuccessful() and result.testsRun and not result.skipped else 1


if __name__ == "__main__":
    sys.exit(main())
