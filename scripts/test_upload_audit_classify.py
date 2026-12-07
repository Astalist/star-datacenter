import unittest

from upload_audit_classify import classify


class UploadAuditClassifyTest(unittest.TestCase):
    def test_classification(self):
        cases = [
            ({'status': {'in_reviewing': True}}, 'reviewing'),
            ({'review': {'status': 2}}, 'normal'),
            ({'status': {'is_prohibited': True}}, 'rejected'),
            ({'review': {'status': 2}, 'visibility': {'status': 1}}, 'normal'),
            ({'review': {'status': 4, 'details': [{'text': '减少推荐'}]}}, 'reduced'),
            ({'status': {'is_delete': True}}, 'deleted'),
            ({}, 'pending'),
        ]
        for work, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(classify(work)[0], expected)


if __name__ == '__main__':
    unittest.main()
