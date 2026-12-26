"""Turn the account's licenses into rows, and what the packages they are for hold."""

import json
from hashlib import sha1
from typing import TYPE_CHECKING, Final

from steam_manager.db.schema.licenses import License, Package, PackageApp
from steam_manager.loader.keyvalues import read_binary
from steam_manager.loader.rows import MalformedAnswerError, iso
from steam_manager.steam.models.licenses import PackageContents

if TYPE_CHECKING:
    from collections.abc import Mapping

    from steam_manager.loader.rows import Findings, Rows
    from steam_manager.steam.models.licenses import LicensesAnswer, PackageInfo

__all__ = ["licenses", "package"]

# SteamKit's EPaymentMethod, at 3fd5b41: every name from 1 to 131, then from 134 to 160.
_FROM_1: Final = """
ActivationCode CreditCard Giropay PayPal Ideal PaySafeCard Sofort GuestPass WebMoney MoneyBookers
AliPay Yandex Kiosk Qiwi GameStop HardwarePromo MoPay BoletoBancario BoaCompraGold
BancoDoBrasilOnline ItauOnline BradescoOnline Pagseguro VisaBrazil AmexBrazil Aura Hipercard
MastercardBrazil DinersCardBrazil AuthorizedDevice MOLPoints ClickAndBuy Beeline Konbini
EClubPoints CreditCardJapan BankTransferJapan PayEasy Zong CultureVoucher BookVoucher
HappymoneyVoucher ConvenientStoreVoucher GameVoucher Multibanco Payshop MaestroBoaCompra OXXO
ToditoCash Carnet SPEI ThreePay IsBank Garanti Akbank YapiKredi Halkbank BankAsya Finansbank
DenizBank PTT CashU SantanderRio AutoGrant WebMoneyJapan OneCard PSE Exito Efecty Paloto
PinValidda MangirKart BancoCreditoDePeru BBVAContinental SafetyPay PagoEfectivo Trustly UnionPay
BitCoin LicensedSite BitCash NetCash Nanaco Tenpay WeChat CashonDelivery CreditCardNodwin
DebitCardNodwin NetBankingNodwin CashCardNodwin WalletNodwin MobileDegica Naranja Cencosud Cabal
PagoFacil Rapipago BancoNacionaldeCostaRica BancoPoplar RedPagos SPE Multicaja RedCompra
ZiraatBank VakiflarBank KuveytTurkBank EkonomiBank Pichincha PichinchaCash Przelewy24 Trustpay
POLi MercadoPago PayU VTCPayWallet MrCash EPS Interac VTCPayCards VTCPayOnlineBanking
VisaElectronBoaCompra CafeFunded OCA Lider WebMoneySteamCardJapan WebMoneySteamCardTopUpJapan
Toss Wallet Valve MasterComp Promotional
"""
_FROM_134: Final = """
MasterSubscription Payco MobileWalletJapan BoletoFlash PIX GCash KakaoPay Dana TrueMoney
TouchnGo LinePay MerPay PayPay AlfaClick Sberbank YooMoney Tinkoff CashInCIS AuPAY AliPayHK
NaverPay Linkaja ShopeePay GrabPay PayNow OnlineBankingThailand CashOptionsThailand
"""
_METHODS: Final[Mapping[int, str]] = (
    dict(enumerate(_FROM_1.split(), start=1))
    | dict(enumerate(_FROM_134.split(), start=134))
    | {256: "OEMTicket", 512: "Split", 1025: "FamilyGroup"}
    | {1: "key", 2: "card", 8: "gift", 64: "automatic", 128: "wallet"}
    | {131: "promotion", 134: "subscription", 1024: "free"}
)
# Pending, expired, cancelled by the user, by Steam, over a disputed payment, not activated,
# borrowed, and cancelled by the publisher.
_ENDED: Final = 0x4 | 0x8 | 0x10 | 0x20 | 0x400 | 0x800 | 0x4000 | 0x40000
_NUMBERS: Final = (
    "minute_limit",
    "minutes_used",
    "flags",
    "license_type",
    "territory_code",
    "change_number",
    "owner_id",
    "initial_period",
    "initial_time_unit",
    "renewal_period",
    "renewal_time_unit",
    "master_package_id",
)
_FIRST: Final = (1).to_bytes(4, "little")


def licenses(answer: LicensesAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the account's licenses into a row each, in Steam's order.

    :param answer: The licenses.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    """
    findings.rest(answer, "licenses", {"eresult", "licenses"})
    dates = ("time_created", "time_next_process")
    others = ("package_id", "payment_method", "purchase_country_code", "access_token")
    for position, license_ in enumerate(answer.licenses):
        findings.rest(license_, "licenses.licenses[]", {*_NUMBERS, *dates, *others})
        method = license_.payment_method
        rows.add(
            License,
            position=position,
            packageid=license_.package_id,
            **{name: iso(getattr(license_, name)) for name in dates},
            payment_method=_METHODS.get(method, str(method)) if method else None,
            in_force=not license_.flags & _ENDED,
            purchase_country_code=license_.purchase_country_code or None,
            **{name: getattr(license_, name) for name in _NUMBERS},
        )


def package(info: PackageInfo, rows: Rows, findings: Findings) -> None:
    """
    Turn what Steam tells of a package into its row, and one for each app it holds.

    :param info: What Steam tells.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted, and so are a size or a hash that
        isn't the contents' and contents that Steam says it held back.
    :raise MalformedAnswerError: When the contents aren't the package's, or can't be read.
    :raise pydantic_core.ValidationError: When a value of theirs isn't of its kind, such as a text
        for a number.
    """
    stored = {"packageid", "change_number", "buffer"}
    findings.rest(info, "package_info", {*stored, "size", "sha", "missing_token"})
    if not info.buffer.startswith(_FIRST):
        message = "its contents don't start with a 1"
        raise MalformedAnswerError(message)
    packed = info.buffer.removeprefix(_FIRST)
    findings.same("package_info.missing_token", info.missing_token, derived=False)
    findings.same("package_info.size", info.size, len(info.buffer))
    findings.same("package_info.sha", info.sha, sha1(packed, usedforsecurity=False).digest())
    whole, number = read_binary(packed), str(info.packageid)
    if whole.keys() != {number}:
        message = "its contents aren't under its number"
        raise MalformedAnswerError(message)
    contents = whole[number]
    held = PackageContents.model_validate(contents)
    rows.add(
        Package,
        packageid=info.packageid,
        change_number=info.change_number,
        billing_type=held.billingtype,
        license_type=held.licensetype,
        status=held.status,
        contents=json.dumps(contents, ensure_ascii=False),
    )
    for appid in held.appids.values():
        rows.add(PackageApp, packageid=info.packageid, appid=appid)
