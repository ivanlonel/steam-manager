from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class CMsgProtoBufHeader(_message.Message):
    __slots__ = ("steamid", "client_sessionid", "jobid_source", "jobid_target", "target_job_name", "eresult")
    STEAMID_FIELD_NUMBER: _ClassVar[int]
    CLIENT_SESSIONID_FIELD_NUMBER: _ClassVar[int]
    JOBID_SOURCE_FIELD_NUMBER: _ClassVar[int]
    JOBID_TARGET_FIELD_NUMBER: _ClassVar[int]
    TARGET_JOB_NAME_FIELD_NUMBER: _ClassVar[int]
    ERESULT_FIELD_NUMBER: _ClassVar[int]
    steamid: int
    client_sessionid: int
    jobid_source: int
    jobid_target: int
    target_job_name: str
    eresult: int
    def __init__(self, steamid: _Optional[int] = ..., client_sessionid: _Optional[int] = ..., jobid_source: _Optional[int] = ..., jobid_target: _Optional[int] = ..., target_job_name: _Optional[str] = ..., eresult: _Optional[int] = ...) -> None: ...

class CMsgMulti(_message.Message):
    __slots__ = ("size_unzipped", "message_body")
    SIZE_UNZIPPED_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_BODY_FIELD_NUMBER: _ClassVar[int]
    size_unzipped: int
    message_body: bytes
    def __init__(self, size_unzipped: _Optional[int] = ..., message_body: _Optional[bytes] = ...) -> None: ...

class CMsgIPAddress(_message.Message):
    __slots__ = ("v4",)
    V4_FIELD_NUMBER: _ClassVar[int]
    v4: int
    def __init__(self, v4: _Optional[int] = ...) -> None: ...

class CMsgClientHello(_message.Message):
    __slots__ = ("protocol_version",)
    PROTOCOL_VERSION_FIELD_NUMBER: _ClassVar[int]
    protocol_version: int
    def __init__(self, protocol_version: _Optional[int] = ...) -> None: ...

class CMsgClientHeartBeat(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CMsgClientLogon(_message.Message):
    __slots__ = ("protocol_version", "deprecated_obfustucated_private_ip", "cell_id", "client_package_version", "client_language", "client_os_type", "should_remember_password", "obfuscated_private_ip", "machine_id", "ui_mode", "chat_mode", "account_name", "steam2_ticket_request", "machine_name", "supports_rate_limit_response", "access_token", "gaming_device_type")
    PROTOCOL_VERSION_FIELD_NUMBER: _ClassVar[int]
    DEPRECATED_OBFUSTUCATED_PRIVATE_IP_FIELD_NUMBER: _ClassVar[int]
    CELL_ID_FIELD_NUMBER: _ClassVar[int]
    CLIENT_PACKAGE_VERSION_FIELD_NUMBER: _ClassVar[int]
    CLIENT_LANGUAGE_FIELD_NUMBER: _ClassVar[int]
    CLIENT_OS_TYPE_FIELD_NUMBER: _ClassVar[int]
    SHOULD_REMEMBER_PASSWORD_FIELD_NUMBER: _ClassVar[int]
    OBFUSCATED_PRIVATE_IP_FIELD_NUMBER: _ClassVar[int]
    MACHINE_ID_FIELD_NUMBER: _ClassVar[int]
    UI_MODE_FIELD_NUMBER: _ClassVar[int]
    CHAT_MODE_FIELD_NUMBER: _ClassVar[int]
    ACCOUNT_NAME_FIELD_NUMBER: _ClassVar[int]
    STEAM2_TICKET_REQUEST_FIELD_NUMBER: _ClassVar[int]
    MACHINE_NAME_FIELD_NUMBER: _ClassVar[int]
    SUPPORTS_RATE_LIMIT_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
    GAMING_DEVICE_TYPE_FIELD_NUMBER: _ClassVar[int]
    protocol_version: int
    deprecated_obfustucated_private_ip: int
    cell_id: int
    client_package_version: int
    client_language: str
    client_os_type: int
    should_remember_password: bool
    obfuscated_private_ip: CMsgIPAddress
    machine_id: bytes
    ui_mode: int
    chat_mode: int
    account_name: str
    steam2_ticket_request: bool
    machine_name: str
    supports_rate_limit_response: bool
    access_token: str
    gaming_device_type: int
    def __init__(self, protocol_version: _Optional[int] = ..., deprecated_obfustucated_private_ip: _Optional[int] = ..., cell_id: _Optional[int] = ..., client_package_version: _Optional[int] = ..., client_language: _Optional[str] = ..., client_os_type: _Optional[int] = ..., should_remember_password: _Optional[bool] = ..., obfuscated_private_ip: _Optional[_Union[CMsgIPAddress, _Mapping]] = ..., machine_id: _Optional[bytes] = ..., ui_mode: _Optional[int] = ..., chat_mode: _Optional[int] = ..., account_name: _Optional[str] = ..., steam2_ticket_request: _Optional[bool] = ..., machine_name: _Optional[str] = ..., supports_rate_limit_response: _Optional[bool] = ..., access_token: _Optional[str] = ..., gaming_device_type: _Optional[int] = ...) -> None: ...

class CMsgClientLogonResponse(_message.Message):
    __slots__ = ("eresult", "heartbeat_seconds", "account_flags", "cell_id")
    ERESULT_FIELD_NUMBER: _ClassVar[int]
    HEARTBEAT_SECONDS_FIELD_NUMBER: _ClassVar[int]
    ACCOUNT_FLAGS_FIELD_NUMBER: _ClassVar[int]
    CELL_ID_FIELD_NUMBER: _ClassVar[int]
    eresult: int
    heartbeat_seconds: int
    account_flags: int
    cell_id: int
    def __init__(self, eresult: _Optional[int] = ..., heartbeat_seconds: _Optional[int] = ..., account_flags: _Optional[int] = ..., cell_id: _Optional[int] = ...) -> None: ...

class CMsgClientLogOff(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CMsgClientLoggedOff(_message.Message):
    __slots__ = ("eresult",)
    ERESULT_FIELD_NUMBER: _ClassVar[int]
    eresult: int
    def __init__(self, eresult: _Optional[int] = ...) -> None: ...

class CMsgClientLicenseList(_message.Message):
    __slots__ = ("eresult", "licenses")
    class License(_message.Message):
        __slots__ = ("package_id", "time_created", "time_next_process", "minute_limit", "minutes_used", "payment_method", "flags", "purchase_country_code", "license_type", "territory_code", "change_number", "owner_id", "initial_period", "initial_time_unit", "renewal_period", "renewal_time_unit", "access_token", "master_package_id")
        PACKAGE_ID_FIELD_NUMBER: _ClassVar[int]
        TIME_CREATED_FIELD_NUMBER: _ClassVar[int]
        TIME_NEXT_PROCESS_FIELD_NUMBER: _ClassVar[int]
        MINUTE_LIMIT_FIELD_NUMBER: _ClassVar[int]
        MINUTES_USED_FIELD_NUMBER: _ClassVar[int]
        PAYMENT_METHOD_FIELD_NUMBER: _ClassVar[int]
        FLAGS_FIELD_NUMBER: _ClassVar[int]
        PURCHASE_COUNTRY_CODE_FIELD_NUMBER: _ClassVar[int]
        LICENSE_TYPE_FIELD_NUMBER: _ClassVar[int]
        TERRITORY_CODE_FIELD_NUMBER: _ClassVar[int]
        CHANGE_NUMBER_FIELD_NUMBER: _ClassVar[int]
        OWNER_ID_FIELD_NUMBER: _ClassVar[int]
        INITIAL_PERIOD_FIELD_NUMBER: _ClassVar[int]
        INITIAL_TIME_UNIT_FIELD_NUMBER: _ClassVar[int]
        RENEWAL_PERIOD_FIELD_NUMBER: _ClassVar[int]
        RENEWAL_TIME_UNIT_FIELD_NUMBER: _ClassVar[int]
        ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
        MASTER_PACKAGE_ID_FIELD_NUMBER: _ClassVar[int]
        package_id: int
        time_created: int
        time_next_process: int
        minute_limit: int
        minutes_used: int
        payment_method: int
        flags: int
        purchase_country_code: str
        license_type: int
        territory_code: int
        change_number: int
        owner_id: int
        initial_period: int
        initial_time_unit: int
        renewal_period: int
        renewal_time_unit: int
        access_token: int
        master_package_id: int
        def __init__(self, package_id: _Optional[int] = ..., time_created: _Optional[int] = ..., time_next_process: _Optional[int] = ..., minute_limit: _Optional[int] = ..., minutes_used: _Optional[int] = ..., payment_method: _Optional[int] = ..., flags: _Optional[int] = ..., purchase_country_code: _Optional[str] = ..., license_type: _Optional[int] = ..., territory_code: _Optional[int] = ..., change_number: _Optional[int] = ..., owner_id: _Optional[int] = ..., initial_period: _Optional[int] = ..., initial_time_unit: _Optional[int] = ..., renewal_period: _Optional[int] = ..., renewal_time_unit: _Optional[int] = ..., access_token: _Optional[int] = ..., master_package_id: _Optional[int] = ...) -> None: ...
    ERESULT_FIELD_NUMBER: _ClassVar[int]
    LICENSES_FIELD_NUMBER: _ClassVar[int]
    eresult: int
    licenses: _containers.RepeatedCompositeFieldContainer[CMsgClientLicenseList.License]
    def __init__(self, eresult: _Optional[int] = ..., licenses: _Optional[_Iterable[_Union[CMsgClientLicenseList.License, _Mapping]]] = ...) -> None: ...

class CMsgClientIsLimitedAccount(_message.Message):
    __slots__ = ("bis_locked_account",)
    BIS_LOCKED_ACCOUNT_FIELD_NUMBER: _ClassVar[int]
    bis_locked_account: bool
    def __init__(self, bis_locked_account: _Optional[bool] = ...) -> None: ...

class CMsgClientPICSProductInfoRequest(_message.Message):
    __slots__ = ("packages", "apps")
    class AppInfo(_message.Message):
        __slots__ = ("appid",)
        APPID_FIELD_NUMBER: _ClassVar[int]
        appid: int
        def __init__(self, appid: _Optional[int] = ...) -> None: ...
    class PackageInfo(_message.Message):
        __slots__ = ("packageid", "access_token")
        PACKAGEID_FIELD_NUMBER: _ClassVar[int]
        ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
        packageid: int
        access_token: int
        def __init__(self, packageid: _Optional[int] = ..., access_token: _Optional[int] = ...) -> None: ...
    PACKAGES_FIELD_NUMBER: _ClassVar[int]
    APPS_FIELD_NUMBER: _ClassVar[int]
    packages: _containers.RepeatedCompositeFieldContainer[CMsgClientPICSProductInfoRequest.PackageInfo]
    apps: _containers.RepeatedCompositeFieldContainer[CMsgClientPICSProductInfoRequest.AppInfo]
    def __init__(self, packages: _Optional[_Iterable[_Union[CMsgClientPICSProductInfoRequest.PackageInfo, _Mapping]]] = ..., apps: _Optional[_Iterable[_Union[CMsgClientPICSProductInfoRequest.AppInfo, _Mapping]]] = ...) -> None: ...

class CMsgClientPICSProductInfoResponse(_message.Message):
    __slots__ = ("apps", "unknown_appids", "packages", "unknown_packageids", "meta_data_only", "response_pending")
    class AppInfo(_message.Message):
        __slots__ = ("appid", "change_number", "missing_token", "sha", "buffer", "only_public", "size")
        APPID_FIELD_NUMBER: _ClassVar[int]
        CHANGE_NUMBER_FIELD_NUMBER: _ClassVar[int]
        MISSING_TOKEN_FIELD_NUMBER: _ClassVar[int]
        SHA_FIELD_NUMBER: _ClassVar[int]
        BUFFER_FIELD_NUMBER: _ClassVar[int]
        ONLY_PUBLIC_FIELD_NUMBER: _ClassVar[int]
        SIZE_FIELD_NUMBER: _ClassVar[int]
        appid: int
        change_number: int
        missing_token: bool
        sha: bytes
        buffer: bytes
        only_public: bool
        size: int
        def __init__(self, appid: _Optional[int] = ..., change_number: _Optional[int] = ..., missing_token: _Optional[bool] = ..., sha: _Optional[bytes] = ..., buffer: _Optional[bytes] = ..., only_public: _Optional[bool] = ..., size: _Optional[int] = ...) -> None: ...
    class PackageInfo(_message.Message):
        __slots__ = ("packageid", "change_number", "missing_token", "sha", "buffer", "size")
        PACKAGEID_FIELD_NUMBER: _ClassVar[int]
        CHANGE_NUMBER_FIELD_NUMBER: _ClassVar[int]
        MISSING_TOKEN_FIELD_NUMBER: _ClassVar[int]
        SHA_FIELD_NUMBER: _ClassVar[int]
        BUFFER_FIELD_NUMBER: _ClassVar[int]
        SIZE_FIELD_NUMBER: _ClassVar[int]
        packageid: int
        change_number: int
        missing_token: bool
        sha: bytes
        buffer: bytes
        size: int
        def __init__(self, packageid: _Optional[int] = ..., change_number: _Optional[int] = ..., missing_token: _Optional[bool] = ..., sha: _Optional[bytes] = ..., buffer: _Optional[bytes] = ..., size: _Optional[int] = ...) -> None: ...
    APPS_FIELD_NUMBER: _ClassVar[int]
    UNKNOWN_APPIDS_FIELD_NUMBER: _ClassVar[int]
    PACKAGES_FIELD_NUMBER: _ClassVar[int]
    UNKNOWN_PACKAGEIDS_FIELD_NUMBER: _ClassVar[int]
    META_DATA_ONLY_FIELD_NUMBER: _ClassVar[int]
    RESPONSE_PENDING_FIELD_NUMBER: _ClassVar[int]
    apps: _containers.RepeatedCompositeFieldContainer[CMsgClientPICSProductInfoResponse.AppInfo]
    unknown_appids: _containers.RepeatedScalarFieldContainer[int]
    packages: _containers.RepeatedCompositeFieldContainer[CMsgClientPICSProductInfoResponse.PackageInfo]
    unknown_packageids: _containers.RepeatedScalarFieldContainer[int]
    meta_data_only: bool
    response_pending: bool
    def __init__(self, apps: _Optional[_Iterable[_Union[CMsgClientPICSProductInfoResponse.AppInfo, _Mapping]]] = ..., unknown_appids: _Optional[_Iterable[int]] = ..., packages: _Optional[_Iterable[_Union[CMsgClientPICSProductInfoResponse.PackageInfo, _Mapping]]] = ..., unknown_packageids: _Optional[_Iterable[int]] = ..., meta_data_only: _Optional[bool] = ..., response_pending: _Optional[bool] = ...) -> None: ...

class CAuthentication_GetPasswordRSAPublicKey_Request(_message.Message):
    __slots__ = ("account_name",)
    ACCOUNT_NAME_FIELD_NUMBER: _ClassVar[int]
    account_name: str
    def __init__(self, account_name: _Optional[str] = ...) -> None: ...

class CAuthentication_GetPasswordRSAPublicKey_Response(_message.Message):
    __slots__ = ("publickey_mod", "publickey_exp", "timestamp")
    PUBLICKEY_MOD_FIELD_NUMBER: _ClassVar[int]
    PUBLICKEY_EXP_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    publickey_mod: str
    publickey_exp: str
    timestamp: int
    def __init__(self, publickey_mod: _Optional[str] = ..., publickey_exp: _Optional[str] = ..., timestamp: _Optional[int] = ...) -> None: ...

class CAuthentication_DeviceDetails(_message.Message):
    __slots__ = ("device_friendly_name", "platform_type", "os_type")
    DEVICE_FRIENDLY_NAME_FIELD_NUMBER: _ClassVar[int]
    PLATFORM_TYPE_FIELD_NUMBER: _ClassVar[int]
    OS_TYPE_FIELD_NUMBER: _ClassVar[int]
    device_friendly_name: str
    platform_type: int
    os_type: int
    def __init__(self, device_friendly_name: _Optional[str] = ..., platform_type: _Optional[int] = ..., os_type: _Optional[int] = ...) -> None: ...

class CAuthentication_BeginAuthSessionViaQR_Request(_message.Message):
    __slots__ = ("device_details", "website_id")
    DEVICE_DETAILS_FIELD_NUMBER: _ClassVar[int]
    WEBSITE_ID_FIELD_NUMBER: _ClassVar[int]
    device_details: CAuthentication_DeviceDetails
    website_id: str
    def __init__(self, device_details: _Optional[_Union[CAuthentication_DeviceDetails, _Mapping]] = ..., website_id: _Optional[str] = ...) -> None: ...

class CAuthentication_AllowedConfirmation(_message.Message):
    __slots__ = ("confirmation_type",)
    CONFIRMATION_TYPE_FIELD_NUMBER: _ClassVar[int]
    confirmation_type: int
    def __init__(self, confirmation_type: _Optional[int] = ...) -> None: ...

class CAuthentication_BeginAuthSessionViaQR_Response(_message.Message):
    __slots__ = ("client_id", "challenge_url", "request_id", "interval")
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    CHALLENGE_URL_FIELD_NUMBER: _ClassVar[int]
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    INTERVAL_FIELD_NUMBER: _ClassVar[int]
    client_id: int
    challenge_url: str
    request_id: bytes
    interval: float
    def __init__(self, client_id: _Optional[int] = ..., challenge_url: _Optional[str] = ..., request_id: _Optional[bytes] = ..., interval: _Optional[float] = ...) -> None: ...

class CAuthentication_BeginAuthSessionViaCredentials_Request(_message.Message):
    __slots__ = ("account_name", "encrypted_password", "encryption_timestamp", "persistence", "website_id", "device_details")
    ACCOUNT_NAME_FIELD_NUMBER: _ClassVar[int]
    ENCRYPTED_PASSWORD_FIELD_NUMBER: _ClassVar[int]
    ENCRYPTION_TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    PERSISTENCE_FIELD_NUMBER: _ClassVar[int]
    WEBSITE_ID_FIELD_NUMBER: _ClassVar[int]
    DEVICE_DETAILS_FIELD_NUMBER: _ClassVar[int]
    account_name: str
    encrypted_password: str
    encryption_timestamp: int
    persistence: int
    website_id: str
    device_details: CAuthentication_DeviceDetails
    def __init__(self, account_name: _Optional[str] = ..., encrypted_password: _Optional[str] = ..., encryption_timestamp: _Optional[int] = ..., persistence: _Optional[int] = ..., website_id: _Optional[str] = ..., device_details: _Optional[_Union[CAuthentication_DeviceDetails, _Mapping]] = ...) -> None: ...

class CAuthentication_BeginAuthSessionViaCredentials_Response(_message.Message):
    __slots__ = ("client_id", "request_id", "interval", "allowed_confirmations", "steamid")
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    INTERVAL_FIELD_NUMBER: _ClassVar[int]
    ALLOWED_CONFIRMATIONS_FIELD_NUMBER: _ClassVar[int]
    STEAMID_FIELD_NUMBER: _ClassVar[int]
    client_id: int
    request_id: bytes
    interval: float
    allowed_confirmations: _containers.RepeatedCompositeFieldContainer[CAuthentication_AllowedConfirmation]
    steamid: int
    def __init__(self, client_id: _Optional[int] = ..., request_id: _Optional[bytes] = ..., interval: _Optional[float] = ..., allowed_confirmations: _Optional[_Iterable[_Union[CAuthentication_AllowedConfirmation, _Mapping]]] = ..., steamid: _Optional[int] = ...) -> None: ...

class CAuthentication_PollAuthSessionStatus_Request(_message.Message):
    __slots__ = ("client_id", "request_id")
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    client_id: int
    request_id: bytes
    def __init__(self, client_id: _Optional[int] = ..., request_id: _Optional[bytes] = ...) -> None: ...

class CAuthentication_PollAuthSessionStatus_Response(_message.Message):
    __slots__ = ("new_client_id", "new_challenge_url", "refresh_token", "account_name")
    NEW_CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    NEW_CHALLENGE_URL_FIELD_NUMBER: _ClassVar[int]
    REFRESH_TOKEN_FIELD_NUMBER: _ClassVar[int]
    ACCOUNT_NAME_FIELD_NUMBER: _ClassVar[int]
    new_client_id: int
    new_challenge_url: str
    refresh_token: str
    account_name: str
    def __init__(self, new_client_id: _Optional[int] = ..., new_challenge_url: _Optional[str] = ..., refresh_token: _Optional[str] = ..., account_name: _Optional[str] = ...) -> None: ...

class CAuthentication_UpdateAuthSessionWithSteamGuardCode_Request(_message.Message):
    __slots__ = ("client_id", "steamid", "code", "code_type")
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    STEAMID_FIELD_NUMBER: _ClassVar[int]
    CODE_FIELD_NUMBER: _ClassVar[int]
    CODE_TYPE_FIELD_NUMBER: _ClassVar[int]
    client_id: int
    steamid: int
    code: str
    code_type: int
    def __init__(self, client_id: _Optional[int] = ..., steamid: _Optional[int] = ..., code: _Optional[str] = ..., code_type: _Optional[int] = ...) -> None: ...

class CAuthentication_UpdateAuthSessionWithSteamGuardCode_Response(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CAuthentication_AccessToken_GenerateForApp_Request(_message.Message):
    __slots__ = ("refresh_token", "steamid", "renewal_type")
    REFRESH_TOKEN_FIELD_NUMBER: _ClassVar[int]
    STEAMID_FIELD_NUMBER: _ClassVar[int]
    RENEWAL_TYPE_FIELD_NUMBER: _ClassVar[int]
    refresh_token: str
    steamid: int
    renewal_type: int
    def __init__(self, refresh_token: _Optional[str] = ..., steamid: _Optional[int] = ..., renewal_type: _Optional[int] = ...) -> None: ...

class CAuthentication_AccessToken_GenerateForApp_Response(_message.Message):
    __slots__ = ("access_token", "refresh_token")
    ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
    REFRESH_TOKEN_FIELD_NUMBER: _ClassVar[int]
    access_token: str
    refresh_token: str
    def __init__(self, access_token: _Optional[str] = ..., refresh_token: _Optional[str] = ...) -> None: ...

class CAuthentication_Token_Revoke_Request(_message.Message):
    __slots__ = ("token", "revoke_action")
    TOKEN_FIELD_NUMBER: _ClassVar[int]
    REVOKE_ACTION_FIELD_NUMBER: _ClassVar[int]
    token: str
    revoke_action: int
    def __init__(self, token: _Optional[str] = ..., revoke_action: _Optional[int] = ...) -> None: ...

class CAuthentication_Token_Revoke_Response(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...
