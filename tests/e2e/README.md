# Local Cognito browser suite

These Playwright fixtures exercise a Zebra Day instance configured for Cognito and two test identities, an operator and an administrator. The hosted Dayhoff service uses its external login broker. Results from this suite apply to the Cognito setup.

The fixtures can create Cognito users or groups, set passwords and assign group membership in the configured user pool. Use a designated test pool and its identities. Supply their credentials through your environment. Browser session state is saved locally under `.auth/`.

| Environment input | Purpose |
| --- | --- |
| `ZDAY_E2E_BASE_URL` | URL of the Cognito-enabled test application |
| `ZDAY_E2E_COGNITO_REGION`, `ZDAY_E2E_COGNITO_USER_POOL_ID` | Region and designated test user pool |
| `ZDAY_E2E_AWS_PROFILE` | AWS profile for fixture administration, when needed |
| `ZDAY_E2E_STANDARD_EMAIL`, `ZDAY_E2E_STANDARD_PASSWORD` | Test operator |
| `ZDAY_E2E_ADMIN_EMAIL`, `ZDAY_E2E_ADMIN_PASSWORD` | Test administrator |

From the repository's configured Python environment, install the Chromium browser for Playwright with `playwright install chromium`. The authentication slice is `pytest tests/e2e/test_auth_e2e.py -m e2e`. The complete browser suite is `pytest tests/e2e/ -m e2e`.
