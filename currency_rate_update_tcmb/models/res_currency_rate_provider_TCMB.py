# Copyright 2023 Yiğit Budak (https://github.com/yibudak)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
from datetime import timedelta

import requests
from lxml.etree import fromstring

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


TCMB_RATE_TYPES = [
    "ForexBuying",
    "ForexSelling",
    "BanknoteBuying",
    "BanknoteSelling",
]
TCMB_BULLETIN_URL = "https://www.tcmb.gov.tr/kurlar/%Y%m/%d%m%Y.xml"
TCMB_TIMEOUT = 30  # seconds


class ResCurrencyRateProviderTCMB(models.Model):
    _inherit = "res.currency.rate.provider"

    service = fields.Selection(
        selection_add=[("TCMB", "Central Bank of the Republic of Turkey")],
        ondelete={"TCMB": "set default"},
    )
    service_rate_type = fields.Selection(
        [
            ("ForexBuying", "Forex Buy"),
            ("ForexSelling", "Forex Sell"),
            ("BanknoteBuying", "Banknote Buy"),
            ("BanknoteSelling", "Banknote Sell"),
        ],
        string="TCMB Rate Type",
        default="ForexBuying",
        required=True,
    )

    def _get_supported_currencies(self):
        self.ensure_one()
        if self.service != "TCMB":
            return super()._get_supported_currencies()

        # List of currencies obrained from:
        # http://www.tcmb.gov.tr/kurlar/today.xml
        return [
            "USD",
            "AUD",
            "DKK",
            "EUR",
            "GBP",
            "CHF",
            "SEK",
            "CAD",
            "KWD",
            "NOK",
            "SAR",
            "JPY",
            "BGN",
            "RON",
            "RUB",
            "IRR",
            "CNY",
            "PKR",
            "QAR",
            "XDR",
            "TRY",
        ]

    @api.model
    def _update_missing_tcmb_rates(self):
        """Fetch the bulletins published since the last update.

        The documents of a day use the bulletin of the day before, which comes
        out in the afternoon. The daily update fetches it only the next morning,
        and tries again a day later when that fails.
        """
        today = fields.Date.context_today(self)
        providers = self.search(
            [
                ("service", "=", "TCMB"),
                ("daily", "=", True),
                ("company_id.currency_rates_autoupdate", "=", True),
                ("last_successful_run", "<", today),
            ]
        )
        for provider in providers.with_context(scheduled=True):
            provider._update(provider.last_successful_run + timedelta(days=1), today)

    def _get_last_tcmb_rates(self, current_date, currencies):
        """Get the rates of the last bulletin published before the given date.

        Args:
            `current_date` (`date`): date to look before
            `currencies` (`list`): list of currencies to check

        Returns:
            `dict`: dictionary of currency rates
        """
        for days in range(1, 30):
            rates = self._get_tcmb_rates(
                current_date - timedelta(days=days), currencies
            )
            if rates is not None:
                return rates
        raise ValueError(
            _("No currency rate available for last 30 days until %s")
            % current_date.strftime("%Y-%m-%d")
        )

    def _obtain_rates(self, base_currency, currencies, date_from, date_to):
        self.ensure_one()
        if self.service != "TCMB":
            return super()._obtain_rates(base_currency, currencies, date_from, date_to)

        invert_calculation = False
        if base_currency != "TRY":
            invert_calculation = True
            if base_currency not in currencies:
                currencies.append(base_currency)

        if "TRY" in currencies:
            currencies.remove("TRY")

        today = fields.Date.context_today(self)
        result = {}
        last_rates = None
        for days in range((date_to - date_from).days + 1):
            single_date = date_from + timedelta(days=days)
            rates = self._get_tcmb_rates(single_date, currencies)
            if rates is None:
                if single_date >= today:
                    # The bulletin can still come: leave the day to a later run
                    break
                _logger.info(
                    _("No currency rate on %s") % single_date.strftime("%Y-%m-%d")
                )
                rates = last_rates or self._get_last_tcmb_rates(single_date, currencies)
            result[single_date.strftime("%Y-%m-%d")] = last_rates = rates

        content = result
        if invert_calculation:
            for k in content.keys():
                base_rate = float(content[k][base_currency])
                for rate in content[k].keys():
                    content[k][rate] = str(float(content[k][rate]) / base_rate)
                content[k]["TRY"] = str(1.0 / base_rate)
        return content

    def rate_retrieve(self, dom, currency, rate_type):
        res = {}
        xpath_currency_rate = "./Currency[@Kod='%s']/%s" % (currency.upper(), rate_type)
        res["rate_currency"] = float(dom.findall(xpath_currency_rate)[0].text)
        xpath_rate_ref = "./Currency[@Kod='%s']/Unit" % currency.upper()
        res["rate_ref"] = float(dom.findall(xpath_rate_ref)[0].text)
        return res

    def _get_tcmb_rates(self, single_date, currencies):
        """Get the rates of the bulletin of a day, None if there is no bulletin.

        TCMB answers 404 for weekends, holidays and a bulletin that is not out
        yet. Every other failure is raised: the bulletin may exist, so the rates
        of an older one must not be stored in its place.
        """
        response = requests.get(
            single_date.strftime(TCMB_BULLETIN_URL), timeout=TCMB_TIMEOUT
        )
        if response.status_code == requests.codes.not_found:
            return None
        response.raise_for_status()
        dom = fromstring(response.content)

        _logger.debug("TCMB sent a valid XML file")
        currency_data = {}
        for currency in currencies:
            currency_data[currency] = {}
            for rate_type in TCMB_RATE_TYPES:
                try:
                    curr_data = self.rate_retrieve(dom, currency, rate_type)
                except TypeError:
                    # This means that the currency type is not exist in the currency list
                    curr_data = {"rate_ref": 1.0, "rate_currency": 1.0}
                currency_data[currency][rate_type] = curr_data["rate_ref"] / (
                    curr_data["rate_currency"] or 1.0
                )

        return currency_data
