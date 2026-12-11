# Copyright © 2024 Province of British Columbia
#
# Licensed under the Apache License, Version 2.0 (the 'License');
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an 'AS IS' BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Enum definitions."""

from enum import Enum

from strr_api.common.enum import BaseEnum, auto


class AuthHeaderType(Enum):
    """Authorization header types."""

    BASIC = "Basic {}"
    BEARER = "Bearer {}"


class ContentType(Enum):
    """Http Content Types."""

    JSON = "application/json"
    FORM_URL_ENCODED = "application/x-www-form-urlencoded"
    PDF = "application/pdf"
    JPEG = "image/jpeg"


class ChannelType(BaseEnum):
    """Channels through which a customer interaction is delivered."""

    EMAIL = auto()
    SMS = auto()
    PHONE = auto()
    SYSTEM = auto()


class InteractionStatus(BaseEnum):
    """Lifecycle status of a customer interaction."""

    QUEUED = auto()
    SENT = auto()
    DELIVERED = auto()
    FAILED = auto()
    OPENED = auto()


class LoginSource(Enum):
    """Login source values."""

    PASSCODE = "PASSCODE"
    BCSC = "BCSC"
    BCEID = "BCEID"
    STAFF = "IDIR"
    BCROS = "BCROS"
    API_GW = "API_GW"
    IDIR = "IDIR"


class Role(Enum):
    """User Role."""

    VIEWER = "view"
    EDITOR = "edit"
    PUBLIC_USER = "public_user"
    ACCOUNT_HOLDER = "account_holder"
    GOV_ACCOUNT_USER = "gov_account_user"
    ANONYMOUS_USER = "anonymous_user"
    ACCOUNT_IDENTITY = "account_identity"
    MANAGE_EFT = "manage_eft"

    SYSTEM = "system"
    TESTER = "tester"

    STAFF = "staff"
    STAFF_VIEW_ACCOUNTS = "view_accounts"
    STAFF_MANAGE_ACCOUNTS = "manage_accounts"
    STAFF_SEARCH = "search"
    STAFF_CREATE_ACCOUNTS = "create_accounts"
    STAFF_MANAGE_BUSINESS = "manage_business"
    STAFF_SUSPEND_ACCOUNTS = "suspend_accounts"

    STRR_EXAMINER = "strr_examiner"
    STRR_INVESTIGATOR = "strr_investigator"
    STRR_AUTOMATION_TESTER = "strr_automation_tester"
    STRR_CANCEL_REGISTRATION = "strr_cancel_registration"
    STRR_TESTER = "strr_tester"


class OAuthScope(str, Enum):
    """OAuth 2.0 Scopes for M2M API authorization."""

    REGISTRATIONS_READ = "strr.registrations:read"
    REGISTRATIONS_EXPORT = "strr.registrations:export"
    REGISTRATIONS_PII_READ = "strr.registrations.pii:read"


class RegistrationStatus(Enum):
    """STRR Registration Status."""

    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    SUSPENDED = "SUSPENDED"
    CANCELLED = "CANCELLED"


class RegistrationNocStatus(Enum):
    """STRR Registration NOC Status."""

    NOC_PENDING = "NOC_PENDING"
    NOC_EXPIRED = "NOC_EXPIRED"


class RegistrationSortBy(Enum):
    """STRR Registration Sort By Columns."""

    ID = 0
    REGISTRATION_NUMBER = 1
    LOCATION = 2
    ADDRESS = 3
    NAME = 4
    STATUS = 5
    SUBMISSION_DATE = 6


class PropertyType(Enum):
    """STRR Property Type."""

    SINGLE_FAMILY_HOME = "Single Family Home"
    SECONDARY_SUITE = "Secondary suite"
    ACCESSORY_DWELLING = "Accessory dwelling unit"
    MULTI_UNIT_HOUSING = "Small scale, multi-unit housing"
    TOWN_HOME = "Town Home"
    CONDO_OR_APT = "Condo or Apartment"
    RECREATIONAL = "Recreational Property"
    BED_AND_BREAKFAST = "Bed and Breakfast"
    STRATA_HOTEL = "Strata Hotel"
    FLOAT_HOME = "Float home"


class PaymentStatus(Enum):
    """Payment status codes."""

    CREATED = "CREATED"
    COMPLETED = "COMPLETED"
    PAID = "PAID"
    APPROVED = "APPROVED"
    DELETED = "DELETED"
    REFUNDED = "REFUNDED"
    FAILED = "FAILED"


class ApplicationType(Enum):
    """STRR Application Types."""

    REGISTRATION = "registration"
    RENEWAL = "renewal"


class RegistrationType(Enum):
    """STRR Registration Types."""

    HOST = "HOST"
    PLATFORM = "PLATFORM"
    STRATA_HOTEL = "STRATA_HOTEL"


class ErrorMessage(Enum):
    """STRR Error Messages."""

    INVALID_REQUEST = "Invalid request"
    APPLICATION_NOT_FOUND = "Application not found."
    INVALID_APPLICATION_STATUS = "Invalid application status."
    APPLICATION_ASSIGN_STATUS = "Only FULL_REVIEW and PROVISIONAL_REVIEW applications can be assigned."
    APPLICATION_TERMINAL_STATE = "Application has reached the final state."
    PROCESSING_ERROR = "An error occurred while processing the request."
    DOCUMENT_NOT_FOUND = "Document not found."
    APPLICATION_NOT_PAID = "Application does not have a payment record."
    REGISTRATION_NOT_FOUND = "Application not found."
    PLATFORM_ISSUE_CERTIFICATE_ERROR = "Certificate is not available for a platform registration."
    INVOICE_CREATION_ERROR = "Error while creating invoice."
    APPLICATION_NOT_MODIFIABLE = "Application cannot be modified."
    ADDRESS_NOT_FOUND = "Address not found."
    REGISTRATION_STATUS_UPDATE_NOT_ALLOWED = "Registration status cannot be updated to the specified status."
    PERMIT_NOT_FOUND = "Permit does not exist."
    STREET_NUMBER_MISMATCH = "Street number does not match with the data in the permit."
    POSTAL_CODE_MISMATCH = "Postal code does not match with the data in the permit."
    UNIT_NUMBER_MISMATCH = "Unit Number does not match with the data in the permit."
    ADDRESS_IN_STR_PROHIBITED_AREA = "Address is in a short-term rentals prohibited area."
    ADDRESS_LOOK_UP_FAILED = "Failed to look up the address."
    APPLICATION_CANNOT_BE_DELETED = "Application in the current status cannot be deleted."
    STRR_REQUIREMENTS_FETCH_ERROR = "Unable to retrieve the short-term rental requirements for the address."
    INVALID_NOC_CONTENT = "Invalid content."
    ADDRESS_MISMATCH = "Address does not match with the data in the permit."
    INVALID_SET_ASIDE_EMAIL_CONTENT = "Invalid message for set aside notifications."
    REGISTRATION_DOCUMENT_UPLOAD_NOC_STATUS = "Document upload is not allowed for the current status."
    REGISTRATION_ID_MISMATCH = "Registration Id does not match the existing registration."
    REGISTRATION_ID_REQUIRED = "Registration Id is required for renewal applications."
    REGISTRATION_ID_NOT_INTEGER = "Registration Id must be an integer."
    REGISTRATION_RENEWAL_NOT_ALLOWED = "Renewal is not allowed for the current registration status."
    RENEWAL_APPLICATION_ALREADY_IN_PROGRESS = (
        "A renewal application is already in progress for this registration. "
        "Continue with your existing renewal application, or wait until it reaches a final decision."
    )
    RENEWAL_APPLICATION_NO_REGISTRATION_ID = "Renewal application does not have a linked registration id."
    RENEWAL_WINDOW_NOT_OPEN = "The renewal period for this registration has not started yet."
    RENEWAL_WINDOW_CLOSED = "The renewal period for this registration has ended."
    EXAMINER_NOTE_TEXT_REQUIRED = "Note text is required."
    EXAMINER_NOTE_TEXT_TOO_LONG = "Note text exceeds maximum length."
    EXAMINER_NOTE_APPLICATION_REGISTERED = (
        "This application is linked to a registration. Add examiner notes on the registration instead."
    )
    EXAMINER_NOTE_APPLICATION_STATUS_NOT_ALLOWED = (
        "Cannot add examiner notes while the application status is {status}. "
        "Notes are only allowed during active examination."
    )


class ApplicationRole(Enum):
    """STRR Application Roles."""

    HOST = "HOST"


class StrataHotelCategory(BaseEnum):
    """Enum of the strata hotel category."""

    FULL_SERVICE = auto()  # pylint: disable=invalid-name
    MULTI_UNIT_NON_PR = auto()  # pylint: disable=invalid-name
    POST_DECEMBER_2023 = auto()  # pylint: disable=invalid-name


class StrrRequirement(BaseEnum):
    """STRR Requirement."""

    BL = "BL"
    PR = "PR"
    PROHIBITED = "PROHIBITED"
    NO_REQ = "NO_REQ"
    PR_EXEMPT_STRATA_HOTEL = "PR_EXEMPT_STRATA_HOTEL"
    PR_EXEMPT_FARM_LAND = "PR_EXEMPT_FARM_LAND"
    PR_EXEMPT_FRACTIONAL_OWNERSHIP = "PR_EXEMPT_FRACTIONAL_OWNERSHIP"
    PLATFORM_MAJOR = "PLATFORM_MAJOR"
    PLATFORM_MINOR = "PLATFORM_MINOR"
    PLATFORM_MEDIUM = "PLATFORM_MEDIUM"
    STRATA_PR = "STRATA_PR"
    STRATA_NO_PR = "STRATA_NO_PR"


class DeliveryStatus(BaseEnum):
    """Canonical email delivery status for interaction recipients."""

    PENDING = "PENDING"
    QUEUED = "QUEUED"
    SENDING = "SENDING"
    DELIVERED = "DELIVERED"
    TEMPORARY_FAILURE = "TEMPORARY_FAILURE"
    PERMANENT_FAILURE = "PERMANENT_FAILURE"
    TECHNICAL_FAILURE = "TECHNICAL_FAILURE"
    BLOCKED = "BLOCKED"


class RecipientRole(BaseEnum):
    """Role classification for an interaction recipient."""

    HOST = "HOST"
    PROPERTY_MANAGER = "PROPERTY_MANAGER"
    REGISTRY_COPY = "REGISTRY_COPY"


class FailureType(BaseEnum):
    """Canonical classification for email delivery failures."""

    PERMANENT_BOUNCE = "PERMANENT_BOUNCE"
    MAILBOX_FULL = "MAILBOX_FULL"
    GATEWAY_ERROR = "GATEWAY_ERROR"
    SUPPRESSION_LIST = "SUPPRESSION_LIST"
