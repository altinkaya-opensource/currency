# Copyright 2026 Ahmet Yiğit Budak (https://github.com/yibudak)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from datetime import date
from unittest.mock import patch

import requests
from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged

BULLETIN = """<?xml version="1.0" encoding="UTF-8"?>
<Tarih_Date>
    <Currency Kod="USD">
        <Unit>1</Unit>
        <ForexBuying>%(rate)s</ForexBuying>
        <ForexSelling>%(rate)s</ForexSelling>
        <BanknoteBuying>%(rate)s</BanknoteBuying>
        <BanknoteSelling>%(rate)s</BanknoteSelling>
    </Currency>
</Tarih_Date>
"""
FRIDAY = date(2026, 10, 23)
SATURDAY = date(2026, 10, 24)
MONDAY = date(2026, 10, 26)


@tagged("post_install", "-at_install")
class TestCurrencyRateUpdateTCMB(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Provider = cls.env["res.currency.rate.provider"]
        cls.env.company.currency_rates_autoupdate = True
        cls.provider = Provider.search(
            [("service", "=", "TCMB"), ("company_id", "=", cls.env.company.id)]
        ) or Provider.create(
            {"service": "TCMB", "currency_ids": [(4, cls.env.ref("base.USD").id)]}
        )
        cls.provider.last_successful_run = FRIDAY

    def _obtain_rates(self, date_from, date_to, answers):
        """Forex buying rates of USD by day, while TCMB gives ``answers``.

        An answer is the USD rate of a bulletin, a status code, a document or an
        error. A day without an answer has no bulletin.
        """

        def get(url, **kwargs):
            day = date(int(url[-8:-4]), int(url[-10:-8]), int(url[-12:-10]))
            answer = answers.get(day, 404)
            if isinstance(answer, Exception):
                raise answer
            response = requests.Response()
            response.url = url
            response.status_code = answer if isinstance(answer, int) else 200
            if isinstance(answer, float):
                answer = BULLETIN % {"rate": answer}
            response._content = str(answer).encode()
            return response

        with patch.object(requests, "get", side_effect=get):
            data = self.provider._obtain_rates("TRY", ["USD"], date_from, date_to)
        return {day: 1 / rates["USD"]["ForexBuying"] for day, rates in data.items()}

    @freeze_time("2026-10-26 09:00:00")
    def test_days_without_bulletin_take_the_last_one(self):
        rates = self._obtain_rates(FRIDAY, MONDAY, {FRIDAY: 40.0})

        self.assertEqual(
            rates, {"2026-10-23": 40.0, "2026-10-24": 40.0, "2026-10-25": 40.0}
        )

    @freeze_time("2026-10-26 09:00:00")
    def test_range_that_starts_without_bulletin(self):
        rates = self._obtain_rates(SATURDAY, SATURDAY, {FRIDAY: 40.0})

        self.assertEqual(rates, {"2026-10-24": 40.0})

    @freeze_time("2026-10-26 13:00:00")
    def test_bulletin_of_today(self):
        rates = self._obtain_rates(MONDAY, MONDAY, {FRIDAY: 40.0, MONDAY: 41.0})

        self.assertEqual(rates, {"2026-10-26": 41.0})

    @freeze_time("2026-10-27 09:00:00")
    def test_failure_is_not_replaced_by_an_older_bulletin(self):
        for answer in (requests.Timeout(), 503, "<html>", "<Tarih_Date/>"):
            with self.subTest(answer=answer), self.assertRaises(Exception):
                self._obtain_rates(FRIDAY, MONDAY, {FRIDAY: 40.0, MONDAY: answer})

    @freeze_time("2026-10-27 09:00:00")
    def test_no_bulletin_for_a_month(self):
        with self.assertRaises(ValueError):
            self._obtain_rates(MONDAY, MONDAY, {})

    @freeze_time("2026-10-26 13:00:00")
    def test_missing_rates_are_asked_until_they_are_stored(self):
        Provider = self.env["res.currency.rate.provider"]
        with patch.object(
            type(Provider),
            "_obtain_rates",
            side_effect=[requests.Timeout(), {}, {"2026-10-26": {}}],
        ) as obtain_rates:
            with self.assertLogs("odoo.addons", "WARNING"):
                Provider._update_missing_tcmb_rates()
            Provider._update_missing_tcmb_rates()
            self.assertEqual(self.provider.last_successful_run, FRIDAY)
            Provider._update_missing_tcmb_rates()
            self.assertEqual(self.provider.last_successful_run, MONDAY)
            Provider._update_missing_tcmb_rates()

        self.assertEqual(obtain_rates.call_count, 3)
        self.assertEqual(obtain_rates.call_args.args[-2:], (SATURDAY, MONDAY))
