import unittest

from app.pdf_parser import parse_entry_details


class ParserTests(unittest.TestCase):
    def test_parse_entry_details_extracts_contact_address_and_comms(self) -> None:
        lines = [
            "John Smith, Founder",
            "123 King Street West",
            "Kitchener, ON  N2G 1A1",
            "Tel:  (519) 123-4567  Fax: (519) 111-1111",
            "example.com",
            "john@example.com",
        ]

        parsed = parse_entry_details(lines)

        self.assertEqual(parsed["contact_name"], "John Smith")
        self.assertEqual(parsed["contact_title"], "Founder")
        self.assertEqual(parsed["address"], "123 King Street West")
        self.assertEqual(parsed["city"], "Kitchener")
        self.assertEqual(parsed["province"], "ON")
        self.assertEqual(parsed["postal_code"], "N2G 1A1")
        self.assertEqual(parsed["phone"], "519-123-4567")
        self.assertEqual(parsed["fax"], "519-111-1111")
        self.assertEqual(parsed["website"], "example.com")
        self.assertEqual(parsed["email"], "john@example.com")


if __name__ == "__main__":
    unittest.main()
