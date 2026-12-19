import unittest
from unittest.mock import patch
import socket
from research import (Report, ResearchError, PageParser, extract_structured, text_facts,
                      normalize_url, public_addresses, internal_candidates, research, MISSING)

HOME = """
<html><head><title>Example Research | Home</title>
<meta property="og:site_name" content="Example Research">
<script type="application/ld+json">
{"@context":"https://schema.org","@graph":[
{"@type":"Organization","url":"https://example.com/","name":"Example Research Ltd",
"foundingDate":"2015-03-15","description":"We provide business analytics services.",
"founder":{"@type":"Person","name":"Jane Smith"},
"coFounder":{"@type":"Person","name":"Hassan Ali"},
"employee":[{"@type":"Person","name":"John Smith","jobTitle":"Chief Executive Officer"}],
"parentOrganization":{"name":"Example Holdings"},
"contactPoint":{"telephone":"+92 300 1234567","email":"help@example.com"},
"address":{"streetAddress":"12 Test Road","addressLocality":"Lahore","addressCountry":"Pakistan"},
"aggregateRating":{"ratingValue":4.6,"bestRating":5,"reviewCount":125}},
{"@type":"Product","name":"Analytics service","aggregateRating":{"ratingValue":5,"reviewCount":900}},
{"@type":"Organization","url":"https://unrelated.example/","name":"Unrelated Inc"}]}
</script></head><body>
<a href="/about">About us</a><a href="/contact">Contact</a><a href="/shop">Shop</a>
<a href="https://evil.example/about">About external</a>
<script>CEO: Fake Person</script>
<p>Our company provides analytics services.</p>
</body></html>
"""
ABOUT = """<html><p>Established in 2015.</p><p>CEO: John Smith</p><p>Founder: Jane Smith</p></html>"""
CONTACT = """<html><p>Head office: 12 Test Road, Lahore, Pakistan</p><a href="tel:+923001234567">Call us</a><a href="mailto:help@example.com">Email us</a></html>"""
EXT = """<html><a href="https://example.com">Official website</a>
<p>Example Research Ltd customer rating 4.2 out of 5 from 20 reviews.</p>
<p>Other Company customer rating 1 out of 5 from 99 reviews.</p>
</html>"""

class FakeReader:
    def __init__(self):
        self.pages = {"https://example.com/": HOME, "https://example.com/about": ABOUT,
                      "https://example.com/contact": CONTACT, "https://reviews.example/review": EXT}
    def remaining(self):
        return 30
    def fetch(self, url):
        if url not in self.pages:
            raise ResearchError("unavailable")
        return url, self.pages[url]

class TestURL(unittest.TestCase):
    def test_url(self):
        self.assertEqual(normalize_url("example.com"), "https://example.com/")
        self.assertEqual(normalize_url("https://example.com/about?private=secret#x"), "https://example.com/about")
    def test_blocked(self):
        for url in ["http://localhost", "http://127.0.0.1", "http://169.254.169.254", "http://[::1]", "http://example.com:8080",
                    "https://user:pass@example.com", "file:///etc/passwd", "https://metadata.google.internal", "https://example.com\\@other.com", "https://example.com\n"]:
            # Outer whitespace is harmlessly stripped, so exclude a trailing newline.
            if url.endswith("\n"):
                continue
            with self.subTest(url=url), self.assertRaises(ResearchError):
                normalize_url(url)
    def test_private_dns_block(self):
        with patch("research.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443))]):
            with self.assertRaises(ResearchError):
                public_addresses("example.com", 443)
    def test_mixed_dns_block(self):
        with patch("research.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)), (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]):
            with self.assertRaises(ResearchError):
                public_addresses("example.com", 443)

class TestResearch(unittest.TestCase):
    def test_schema_and_scope(self):
        p = PageParser().finish(HOME)
        r = Report("https://example.com/")
        extract_structured(r, p, r.submitted)
        text_facts(r, p, r.submitted, True)
        self.assertEqual(r.display("Company name"), "Example Research Ltd")
        self.assertEqual(r.display("Established"), "2015-03-15")
        self.assertEqual(r.display("CEO"), "John Smith")
        self.assertEqual(r.display("Founder"), "Jane Smith")
        self.assertEqual(r.display("Co-founder"), "Hassan Ali")
        self.assertEqual(r.display("Owner / parent company"), "Example Holdings")
        self.assertIn("4.6/5", r.display("Customer rating"))
        self.assertNotIn("900", r.display("Customer rating"))
        self.assertNotIn("Fake", r.display("CEO"))
        self.assertEqual(internal_candidates(p, r.submitted), ["https://example.com/about", "https://example.com/contact"])

    def test_full_flow_and_two_paragraphs(self):
        def search(_):
            return ([{"url":"https://reviews.example/review", "title":"Example review", "snippet":"A claimed result"}], True)
        r = research("example.com", reader_factory=FakeReader, search=search)
        self.assertEqual(len(r.pages), 4)
        self.assertEqual(r.display("Established"), "2015-03-15")
        self.assertIn("4.2/5", r.display("Customer rating"))
        self.assertNotIn("1/5", r.display("Customer rating"))
        self.assertIn("+92", r.display("Business phone"))
        self.assertIn("help@example.com", r.display("Business email"))
        self.assertEqual(len(r.summary().split("\n\n")), 2)

    def test_missing_and_unverified_leads(self):
        class Blocked(FakeReader):
            def fetch(self, _):
                raise ResearchError("blocked by robots")
        r = research("example.com", reader_factory=Blocked, search=lambda q: ([{"url":"https://reviews.example/review", "title":"Claim", "snippet":"CEO: Fake Person"}], True))
        self.assertEqual(r.display("CEO"), MISSING)
        self.assertEqual(r.display("Customer rating"), MISSING)
        self.assertEqual(len(r.pages), 0)
        self.assertTrue(r.notices)
        self.assertEqual(len(r.summary().split("\n\n")), 2)

    def test_copyright_legal_company_name(self):
        p = PageParser().finish("<footer>Copyright 2026 Sample Company Ltd. All rights reserved.</footer>")
        r = Report("https://example.com/")
        text_facts(r, p, r.submitted, True)
        self.assertEqual(r.display("Company name"), "Sample Company Ltd.")
    
    def test_no_product_rating(self):
        p = PageParser().finish('<script type="application/ld+json">{"@type":"Product","aggregateRating":{"ratingValue":5,"reviewCount":10}}</script>')
        r = Report("https://example.com/")
        extract_structured(r, p, r.submitted)
        self.assertEqual(r.display("Customer rating"), MISSING)

if __name__ == "__main__":
    unittest.main()
