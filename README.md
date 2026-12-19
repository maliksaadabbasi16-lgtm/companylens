# CompanyLens — Version 1.0

**Free-to-use, live company research web application.**

Enter a publicly accessible company website URL. CompanyLens reads public
website pages, discovers about/contact/leadership pages, searches the web,
and builds a two-paragraph overview with evidence links. It does not require a
paid AI API, an API key, a company database, a visitor login, or permanent
research storage.

## 01 · Publish online for free (recommended)

The source is designed for **Streamlit Community Cloud**. Hugging Face's
documentation now says creation of new compute-backed Gradio/Docker Spaces
requires a paid plan, although CPU Basic itself has no hourly price. Streamlit
Community Cloud currently offers free hosting for this kind of project, subject
to its usage and resource limits. A publishing account is needed; visitors of a
public app do not need to sign in.

1. Extract the ZIP on your computer. Open the extracted `CompanyLens_AI_v1`
   folder.
2. Sign in at [GitHub](https://github.com/) and create a new **public repository**.
   Suggested repository name: `companylens`. Do not put secrets or private
   information into this repository.
3. Upload the **contents** of the project folder to the repository root, including
   `app.py`, `research.py`, `requirements.txt`, `README.md` and
   `.streamlit/config.toml`. The `tests/` folder is optional for deployment.
   If your uploader hides dot-files, create `.streamlit/config.toml` using
   GitHub's Add file > Create new file.
4. Go to [Streamlit Community Cloud](https://share.streamlit.io/) and sign in
   with GitHub. Authorize the GitHub connection when asked.
5. Select **Create app**, then **Yup, I have an app**.
6. Choose your GitHub repository, branch `main`, and main file path `app.py`.
   Under advanced settings select Python 3.12 if available.
7. Optionally choose an available subdomain such as
   `companylens-yourname`. Click **Deploy**.
8. When the app is running, open the generated `.streamlit.app` address.
   Make sure viewing access is public, then share the actual address with others.
9. Enter a real company website. Check the cited evidence for every claimed
   fact; look for warnings when web search or crawling is unavailable.

Do not upgrade to paid services to run this version. No API keys are needed.
A free service may sleep, throttle requests, or change its policies.

Official instructions:
- https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy
- https://docs.streamlit.io/deploy/streamlit-community-cloud
- https://huggingface.co/docs/hub/en/spaces-overview

## 02 · Run on Windows for development

Install Python 3.12 from https://www.python.org/downloads/ (check **Add Python to
PATH** on the installer if offered). Open Command Prompt in this project folder.

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Open the localhost URL shown in Command Prompt. Close the window or press
Ctrl+C to stop the local development server. This does not publish the app online.

macOS/Linux:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

## 03 · What it can find

- Company name: qualifying organization metadata or clear legal-name publisher
  statement. A site title is shown only as an unconfirmed label.
- Products and activities: published company descriptions, not fabricated copy.
- Establishment date: source-provided full date, month/year, or year only.
  Incorporation dates are not assumed to be establishment dates.
- CEO, founders, co-founders, owner/parent organization: explicit labels and
  relevant evidence. An employee is not automatically treated as CEO or owner.
- Published business phone and email; office addresses and explicitly labeled
  headquarters. An ordinary published address is not assumed to be headquarters.
- Customer rating and count: explicit company-level rating information, with
  source. Product-level ratings are excluded. A company-reported rating is
  identified as such and is not independent verification.
- Individual source excerpts and direct links; unverified search leads are
  separately labeled and never promoted to confirmed facts.

The two paragraphs cover company identity, activities, leadership and
establishment, then contact information and reputation. Use the Copy overview
expander and its copy icon to put the text on your clipboard.

## 04 · Architecture and limitations

```
URL → validation/robots.txt → website + related public pages
                   └───────→ public web search (DDGS)
                                      ↓
                       source-bound extraction
                                      ↓
                    2 paragraphs + detail + evidence
```

The first version uses **deterministic evidence-based extraction**, not a
generative AI model. This avoids paid AI inference, hallucinated facts and
large model memory requirements on free public hosting. Open-source model
integration can be evaluated as a future version, but should not override the
source evidence. Extraction is primarily designed for English and standard
HTML/Schema.org data; JavaScript-only websites, PDFs, paywalls, CAPTCHA,
non-English prose, and pages that prohibit automated crawling may not work.
Some organizational markup does not identify an explicit URL; that data may
be omitted to prevent attributing unrelated businesses to the input website.
No rating is available merely because a company exists. No exact founding date
or legal beneficial owner can be guaranteed for every website.

The public-search adapter uses DDGS (no paid API key). Availability depends on
the public search engine, which may restrict automated requests or block a host.
External search results are only candidates; external facts require a link back
to the submitted company website and a matching company name. Sources can
misreport facts, so this is not a legal company registry or guaranteed
verification service.

No user accounts, database, permanent research cache, history or stored report
are implemented. Streamlit uses transient session data to render the page.
Search providers receive relevant domain/company-name queries, and hosting
providers may retain operational logs according to their own policies. Do not
enter private or signed URLs; URL query parameters are stripped. Use only public
business contact details. Do not use this service to gather private individual
contact details.

Security: HTTP/HTTPS standard ports only; rejects literal IPs and non-public DNS
answers; pins connections to validated public IP addresses; validates every
redirect; checks robots.txt; limits page size, crawl depth, request count and
concurrent research tasks. Fetches HTML/text without running scripts. Network
timeouts and bounded crawling protect a free public service. For a heavily used
production deployment, add upstream abuse protection and a restricted outbound
network policy; the prototype is not a fully audited production security system.

## 05 · Project structure

```
CompanyLens_AI_v1/
  app.py                    Streamlit user interface
  research.py               Research and source extraction
  requirements.txt          Python dependencies
  .streamlit/config.toml    Theme and privacy configuration
  .gitignore
  tests/test_research.py    Offline automated checks
  tests/test_interface.py   Interface smoke test
  README.md                 This guide
```

Run core tests without installing dependencies (the UI smoke test is skipped if Streamlit is absent):

```sh
python -m unittest discover -s tests -v
```

The offline tests use fictional fixture pages; they do not demonstrate access to
real websites from a production host. Live internet access, DDGS search and
the Streamlit interface should be smoke-tested after installation/deployment.
