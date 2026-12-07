# Copyright © 2024 Province of British Columbia
#
# Licensed under the BSD 3 Clause License, (the "License");
# you may not use this file except in compliance with the License.
# The template for the license can be found here
#    https://opensource.org/license/bsd-3-clause/
#
# Redistribution and use in source and binary forms,
# with or without modification, are permitted provided that the
# following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its contributors
#    may be used to endorse or promote products derived from this software
#    without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS “AS IS”
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
# THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

# pylint: disable=R0912
# pylint: disable=R0915

"""Registration Application Model."""

from __future__ import annotations

import copy
import logging
import time
from typing import List, Optional

from nanoid import generate
from sqlalchemy import Boolean, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Query, backref, joinedload
from sqlalchemy_utils.types.ts_vector import TSVectorType

from strr_api.common.enum import BaseEnum, auto
from strr_api.enums.enum import ApplicationType, StrrRequirement
from strr_api.models.base_model import BaseModel
from strr_api.models.dataclass import ApplicationSearch
from strr_api.models.interactions import CustomerInteraction
from strr_api.models.rental import Registration, RentalProperty
from strr_api.models.user import User

from .db import db

logger = logging.getLogger("api")


def _generate_application_number() -> str:
    """Generate an application number."""
    return generate(alphabet="0123456789", size=14)


class Application(BaseModel):
    """Stores the STRR Applications."""

    class Status(BaseEnum):
        """Enum of the application statuses."""

        DRAFT = auto()  # pylint: disable=invalid-name
        PAYMENT_DUE = auto()  # pylint: disable=invalid-name
        PAID = auto()  # pylint: disable=invalid-name
        AUTO_APPROVED = auto()  # pylint: disable=invalid-name
        PROVISIONALLY_APPROVED = auto()  # pylint: disable=invalid-name
        FULL_REVIEW_APPROVED = auto()  # pylint: disable=invalid-name
        PROVISIONAL_REVIEW = auto()  # pylint: disable=invalid-name
        ADDITIONAL_INFO_REQUESTED = auto()  # pylint: disable=invalid-name
        FULL_REVIEW = auto()  # pylint: disable=invalid-name
        DECLINED = auto()  # pylint: disable=invalid-name
        PROVISIONALLY_DECLINED = auto()  # pylint: disable=invalid-name
        PROVISIONAL = auto()  # pylint: disable=invalid-name
        NOC_PENDING = auto()  # pylint: disable=invalid-name
        NOC_EXPIRED = auto()  # pylint: disable=invalid-name
        PROVISIONAL_REVIEW_NOC_PENDING = auto()  # pylint: disable=invalid-name
        PROVISIONAL_REVIEW_NOC_EXPIRED = auto()  # pylint: disable=invalid-name

    __tablename__ = "application"

    id = db.Column(db.Integer, primary_key=True)
    application_json = db.Column("application_json", JSONB, nullable=False)
    application_number = db.Column(db.String(14), unique=True, nullable=False)
    application_date = db.Column(
        "application_date", db.DateTime(timezone=True), server_default=func.now()  # pylint:disable=not-callable
    )  # pylint:disable=not-callable
    type = db.Column("type", db.String(50), nullable=False, index=True)
    registration_type = db.Column(db.Enum(Registration.RegistrationType), index=True, nullable=True)
    status = db.Column("status", db.String(50), default=Status.DRAFT, index=True)
    decision_date = db.Column("decision_date", db.DateTime(timezone=True))

    # maps to invoice id created by the pay-api (used for getting receipt)
    invoice_id = db.Column(db.Integer, nullable=True)
    payment_status_code = db.Column("payment_status_code", db.String(50))
    payment_completion_date = db.Column("payment_completion_date", db.DateTime(timezone=True))
    payment_account = db.Column("payment_account", db.String(30))

    # Relationships
    registration_id = db.Column("registration_id", db.Integer, db.ForeignKey("registrations.id"), nullable=True)
    submitter_id = db.Column("submitter_id", db.Integer, db.ForeignKey("users.id"))
    reviewer_id = db.Column("reviewer_id", db.Integer, db.ForeignKey("users.id"), nullable=True)
    decider_id = db.Column("decider_id", db.Integer, db.ForeignKey("users.id"), nullable=True)

    is_set_aside = db.Column(Boolean, default=False)

    application_tsv = db.Column(
        TSVectorType("application_json", regconfig="english"),
        db.Computed("jsonb_to_tsvector('english', \"application_json\", '[\"string\"]')", persisted=True),
    )

    __table_args__ = (
        # Indexing the application_tsv column
        db.Index("idx_application_tsv", application_tsv, postgresql_using="gin"),
        db.Index(
            "idx_gin_application_json_path_ops",
            "application_json",
            postgresql_using="gin",
            postgresql_ops={"application_json": "jsonb_path_ops"},
        ),
        # Critical for Registration sub-status filtering: the dashboard runs a
        # correlated "latest application per registration" scalar subquery
        # ordered by application_date DESC. Without this composite index the
        # planner falls back to a seq scan on the application table for every
        # candidate registration row, which caused CPU spikes in production.
        db.Index(
            "ix_application_registration_id_date",
            "registration_id",
            application_date.desc(),
        ),
        db.Index(
            "ix_application_registration_id_type",
            "registration_id",
            "type",
            postgresql_where=db.text("registration_id IS NOT NULL"),
        ),
        db.Index(
            "ix_application_payment_account",
            "payment_account",
            postgresql_where=db.text("payment_account IS NOT NULL"),
        ),
        db.Index(
            "ix_application_reviewer_id",
            "reviewer_id",
            postgresql_where=db.text("reviewer_id IS NOT NULL"),
        ),
        db.Index(
            "ix_application_query_linked_modified_id",
            db.text("COALESCE(modified, created)"),
            "id",
            postgresql_where=db.text("registration_id IS NOT NULL AND status <> 'DRAFT'"),
        ),
        db.Index(
            "ix_application_query_submitted_modified_id",
            db.text("COALESCE(modified, created)"),
            "id",
            postgresql_where=db.text("status <> 'DRAFT'"),
        ),
    )

    submitter = db.relationship(
        "User",
        backref=backref("submitter", uselist=False),
        foreign_keys=[submitter_id],
    )
    reviewer = db.relationship(
        "User",
        backref=backref("application_reviewer", uselist=False),
        foreign_keys=[reviewer_id],
    )
    decider = db.relationship(
        "User",
        backref=backref("application_decider", uselist=False),
        foreign_keys=[decider_id],
    )
    # Currently this relects a one-to-one, although the RFC depicted a many-to-one relationship
    registration = db.relationship(
        "Registration",
        backref=backref("registration", uselist=False),
        foreign_keys=[registration_id],
    )

    noc = db.relationship("NoticeOfConsideration", back_populates="application", uselist=False)

    @property
    def has_email_delivery_failure(self) -> bool:
        """Return whether this application has any failed email delivery recipient."""
        cached = getattr(self, "_has_email_delivery_failure", None)
        if cached is not None:
            return bool(cached)
        try:
            return CustomerInteraction.has_application_email_delivery_failure(self.id)
        except Exception:  # pylint: disable=broad-exception-caught
            return False

    @classmethod
    def find_by_id(cls, application_id: int) -> Application | None:
        """Return the application by id."""
        return cls.query.filter_by(id=application_id).one_or_none()

    @classmethod
    def find_by_invoice_id(cls, invoice_id: int) -> Application | None:
        """Return the application by invoice id."""
        return cls.query.filter_by(invoice_id=invoice_id).one_or_none()

    @classmethod
    def generate_unique_application_number(cls):  # pylint: disable=inconsistent-return-statements
        """Generate a unique application number."""
        max_attempts = 10
        for _ in range(max_attempts):
            new_number = _generate_application_number()
            if not cls.query.filter_by(application_number=new_number).first():
                return new_number
        raise ValueError("Failed to generate a unique application number")

    @classmethod
    def find_by_application_number(cls, application_number: str) -> Application | None:
        """Return the application by application number."""
        return cls.query.filter_by(application_number=application_number).one_or_none()

    @classmethod
    def get_application_by_account(cls, account_id: int, application_id: int) -> Application | None:
        """Return the application by application_id and account_id."""
        return cls.query.filter_by(id=application_id, payment_account=account_id).one_or_none()

    @classmethod
    def apply_serialization_eager_loading(cls, query: Query) -> Query:
        """Attach joinedload/selectinload options for ApplicationSerializer.to_dict to avoid N+1 queries."""
        return query.options(
            joinedload(cls.submitter),
            joinedload(cls.reviewer),
            joinedload(cls.decider),
            joinedload(cls.noc),
            joinedload(cls.registration).joinedload(Registration.rental_property).joinedload(RentalProperty.address),
            joinedload(cls.registration).selectinload(Registration.certificates),
            joinedload(cls.registration).selectinload(Registration.documents),
        )

    @classmethod
    def _apply_common_search_filters(cls, query: Query, filter_criteria: ApplicationSearch) -> Query:
        """Apply shared filter criteria for both list and search application queries."""
        if filter_criteria.registration_types:
            query = cls._filter_by_registration_types(filter_criteria.registration_types, query)
        if filter_criteria.record_number and filter_criteria.record_number.strip():
            query = cls._filter_by_application_registration_number(filter_criteria.record_number, query)
        if filter_criteria.statuses or filter_criteria.registration_statuses:
            query = cls._filter_by_application_or_registration_status(
                filter_criteria.statuses, filter_criteria.registration_statuses, query
            )
        if filter_criteria.assignee and filter_criteria.assignee.strip():
            query = cls._filter_by_assignee(filter_criteria.assignee, query)
        if filter_criteria.requirements:
            query = cls._filter_by_application_requirement(filter_criteria.requirements, query)
        local_gov = filter_criteria.local_gov.strip() if filter_criteria.local_gov else None
        if local_gov:
            query = query.filter(
                Application.registration_type == Registration.RegistrationType.HOST,
                Application.application_json["registration"]["strRequirements"]["organizationNm"].astext.ilike(
                    f"%{local_gov}%"
                ),
            )
        return cls._apply_email_failure_filter(query, filter_criteria.has_email_failure)

    @classmethod
    def _apply_sort_and_paginate(cls, query: Query, filter_criteria: ApplicationSearch):
        """Apply eager loading, sorting, pagination, and batch email-failure flag hydration."""
        query = cls.apply_serialization_eager_loading(query)
        sort_column = getattr(Application, filter_criteria.sort_by, Application.id)
        if filter_criteria.sort_order and filter_criteria.sort_order.lower() == "asc":
            query = query.order_by(sort_column.asc())
        else:
            query = query.order_by(sort_column.desc())
        paginated_result = query.paginate(per_page=filter_criteria.limit, page=filter_criteria.page)
        CustomerInteraction.populate_application_email_failure_flags(
            paginated_result.items, known_filter=filter_criteria.has_email_failure
        )
        return paginated_result

    @classmethod
    def find_by_account(
        cls, account_id: int, filter_criteria: ApplicationSearch, is_examiner: bool
    ) -> Application | None:
        """Return the application by account, filter criteria."""
        start_time = time.perf_counter()
        query = cls.query
        if not is_examiner:
            query = query.filter_by(payment_account=account_id)
        query = cls._apply_common_search_filters(query, filter_criteria)
        query = cls._apply_draft_and_scope_filters(query, filter_criteria)
        paginated_result = cls._apply_sort_and_paginate(query, filter_criteria)
        logger.info(
            "Application.find_by_account sql_query=%.2fms count=%d total=%d",
            (time.perf_counter() - start_time) * 1000,
            len(paginated_result.items),
            paginated_result.total,
        )
        return paginated_result

    @classmethod
    def _apply_draft_and_scope_filters(cls, query, filter_criteria: ApplicationSearch):
        """Apply draft exclusion and applications-only scope filters."""
        if not filter_criteria.include_draft_registration:
            query = query.filter(
                ~db.and_(
                    Application.status == Application.Status.DRAFT,
                    Application.type == ApplicationType.REGISTRATION.value,
                )
            )
        if not filter_criteria.include_draft_renewal:
            query = query.filter(
                ~db.and_(
                    Application.status == Application.Status.DRAFT,
                    Application.type == ApplicationType.RENEWAL.value,
                )
            )
        if filter_criteria.applications_only:
            query = query.filter(Application.registration_id.is_(None))
            no_reg_in_json = db.or_(
                Application.application_json["header"]["registrationId"].astext.is_(None),
                Application.application_json["header"]["registrationId"].astext == "",
            )
            query = query.filter(no_reg_in_json)
        return query

    @classmethod
    def _apply_email_failure_filter(cls, query, has_email_failure: bool | None):
        """Apply email delivery failure filter expression."""
        if has_email_failure is True:
            return query.filter(CustomerInteraction.application_email_failure_exists_expr(Application.id))
        if has_email_failure is False:
            return query.filter(~CustomerInteraction.application_email_failure_exists_expr(Application.id))
        return query

    @classmethod
    def get_by_registration_id(cls, registration_id: int) -> Application | None:
        """Return the application associated with a given registration_id."""
        return cls.query.filter_by(registration_id=registration_id).one_or_none()

    @classmethod
    def get_all_by_registration_id(cls, registration_id: int) -> list[Application]:
        """Return all applications associated with a given registration_id."""
        return cls.query.filter_by(registration_id=registration_id).all()

    @classmethod
    def find_non_terminal_renewal_for_payment_account(
        cls,
        payment_account: str | int | None,
        registration_id: int,
        finished_status_values: tuple[str, ...],
        exclude_application_id: int | None = None,
    ) -> Application | None:
        """Return a renewal for this account+registration that is not in one of the finished statuses, if any.

        exclude_application_id leaves out the application being submitted, so a draft isn't its own conflict.
        """
        if payment_account is None:
            return None
        query = cls.query.filter(
            cls.type == ApplicationType.RENEWAL.value,
            cls.registration_id == registration_id,
            cls.payment_account == str(payment_account),
            ~cls.status.in_(finished_status_values),
        )
        if exclude_application_id is not None:
            query = query.filter(cls.id != exclude_application_id)
        return query.order_by(cls.id.desc()).first()

    @classmethod
    def _filter_by_application_registration_number(cls, search_term: str, query: Query) -> Query:
        """Filter query by application or registration number."""
        if not search_term:
            return query

        search_term = search_term.strip()
        return query.filter(
            db.or_(
                Application.application_number.ilike(f"%{search_term}%"),
                db.exists().where(
                    db.and_(
                        Registration.id == Application.registration_id,
                        Registration.registration_number.ilike(f"%{search_term}%"),
                    )
                ),
            )
        )

    @classmethod
    def _filter_by_registration_types(cls, registration_types: List[str], query: Query) -> Query:
        """Filter query by registration types."""
        if not registration_types:
            return query

        registration_types = [type.upper() for type in registration_types if type]
        return query.filter(Application.registration_type.in_(registration_types))

    @classmethod
    def _filter_by_assignee(cls, assignee: str, query: Query) -> Query:
        """Filter query by assignee."""
        if not assignee:
            return query

        return query.filter(
            db.exists().where(db.and_(User.id == Application.reviewer_id, User.username.ilike(f"%{assignee.strip()}%")))
        )

    @classmethod
    def _get_host_requirement_condition(cls, req: str):
        """Get condition for host requirement."""
        host_req_mapping = {
            StrrRequirement.BL.value: {"registration": {"strRequirements": {"isBusinessLicenceRequired": True}}},
            StrrRequirement.PR.value: {"registration": {"strRequirements": {"isPrincipalResidenceRequired": True}}},
            StrrRequirement.PROHIBITED.value: {"registration": {"strRequirements": {"isStrProhibited": True}}},
        }
        pr_exempt_mapping = {
            StrrRequirement.PR_EXEMPT_STRATA_HOTEL.value: "STRATA_HOTEL",
            StrrRequirement.PR_EXEMPT_FARM_LAND.value: "FARM_LAND",
            StrrRequirement.PR_EXEMPT_FRACTIONAL_OWNERSHIP.value: "FRACTIONAL_OWNERSHIP",
        }

        if req == StrrRequirement.NO_REQ.value:
            return db.or_(
                Application.application_json["registration"]["strRequirements"]["isStraaExempt"].astext == "true",
                db.and_(
                    Application.application_json["registration"]["strRequirements"]["isBusinessLicenceRequired"].astext
                    == "false",
                    Application.application_json["registration"]["strRequirements"][
                        "isPrincipalResidenceRequired"
                    ].astext
                    == "false",
                ),
            )

        if req in host_req_mapping:
            return Application.application_json.contains(host_req_mapping[req])

        if req in pr_exempt_mapping:
            return Application.application_json.contains(
                {"registration": {"unitDetails": {"prExemptReason": pr_exempt_mapping[req]}}}
            )

        return None

    @classmethod
    def _get_platform_requirement_condition(cls, req: str):
        """Get condition for platform requirement."""
        platform_req_mapping = {
            StrrRequirement.PLATFORM_MAJOR.value: "THOUSAND_AND_ABOVE",
            StrrRequirement.PLATFORM_MEDIUM.value: "BETWEEN_250_AND_999",
            StrrRequirement.PLATFORM_MINOR.value: "LESS_THAN_250",
        }

        if req in platform_req_mapping:
            return Application.application_json.contains(
                {"registration": {"platformDetails": {"listingSize": platform_req_mapping[req]}}}
            )

        return None

    @classmethod
    def _get_strata_requirement_condition(cls, req: str):
        """Get condition for strata requirement."""
        if req == StrrRequirement.STRATA_NO_PR.value:
            return Application.application_json.contains(
                {"registration": {"strataHotelDetails": {"category": "MULTI_UNIT_NON_PR"}}}
            )
        elif req == StrrRequirement.STRATA_PR.value:
            return db.or_(
                Application.application_json.contains(
                    {"registration": {"strataHotelDetails": {"category": "FULL_SERVICE"}}}
                ),
                Application.application_json.contains(
                    {"registration": {"strataHotelDetails": {"category": "POST_DECEMBER_2023"}}}
                ),
            )

        return None

    @classmethod
    def _collect_requirement_conditions(cls, requirement: list[str]):
        """Build host, platform, and strata condition lists from requirement filters."""
        host_requirement_conditions = []
        platform_requirement_conditions = []
        strata_requirement_conditions = []

        for req in requirement:
            if req == StrrRequirement.BL.value and StrrRequirement.PR.value in requirement:
                host_requirement_conditions.append(
                    db.or_(
                        cls._get_host_requirement_condition(StrrRequirement.BL.value),
                        cls._get_host_requirement_condition(StrrRequirement.PR.value),
                    )
                )
                continue
            if req == StrrRequirement.PR.value and StrrRequirement.BL.value in requirement:
                continue

            host_condition = cls._get_host_requirement_condition(req)
            if host_condition is not None:
                host_requirement_conditions.append(host_condition)
                continue

            platform_condition = cls._get_platform_requirement_condition(req)
            if platform_condition is not None:
                platform_requirement_conditions.append(platform_condition)
                continue

            strata_condition = cls._get_strata_requirement_condition(req)
            if strata_condition is not None:
                strata_requirement_conditions.append(strata_condition)

        return host_requirement_conditions, platform_requirement_conditions, strata_requirement_conditions

    @classmethod
    def _filter_by_application_requirement(cls, requirement: list[str], query: Query) -> Query:
        """Filter query by requirements."""
        if not requirement:
            return query

        host_list, platform_list, strata_list = cls._collect_requirement_conditions(requirement)
        combined_conditions = []
        if host_list:
            combined_conditions.append(db.and_(*host_list))
        if platform_list:
            combined_conditions.append(db.and_(*platform_list))
        if strata_list:
            combined_conditions.append(db.and_(*strata_list))
        if combined_conditions:
            query = query.filter(db.or_(*combined_conditions))
        return query

    @classmethod
    def _filter_by_application_or_registration_status(
        cls, statuses: Optional[List[str]], registration_statuses: Optional[List[str]], query: Query
    ) -> Query:
        """Filter query by application statuses OR registration statuses."""
        conditions = []
        if statuses:
            statuses = [status.upper() for status in statuses if status]
            if statuses:
                conditions.append(Application.status.in_(statuses))

        if registration_statuses:
            registration_statuses = [status.upper() for status in registration_statuses if status]
            if registration_statuses:
                conditions.append(
                    db.exists().where(
                        (Registration.id == Application.registration_id)
                        & (Registration.status.in_(registration_statuses))
                    )
                )

        if not conditions:
            return query

        return query.filter(db.or_(*conditions))

    @classmethod
    def search_applications(cls, filter_criteria: ApplicationSearch):
        """Returns the applications matching the search criteria."""
        start_time = time.perf_counter()
        query = cls.query
        if filter_criteria.account_id:
            query = query.filter(Application.payment_account == str(filter_criteria.account_id))
        search_text = filter_criteria.search_text.strip() if filter_criteria.search_text else None
        if search_text:
            query = query.filter(
                db.or_(
                    Application.application_tsv.match(search_text),
                    Application.application_number.ilike(f"%{search_text}%"),
                )
            )
        query = cls._apply_common_search_filters(query, filter_criteria)
        if not filter_criteria.account_id:
            query = query.filter(Application.status != Application.Status.DRAFT)
        paginated_result = cls._apply_sort_and_paginate(query, filter_criteria)
        logger.info(
            "Application.search_applications sql_query=%.2fms count=%d total=%d",
            (time.perf_counter() - start_time) * 1000,
            len(paginated_result.items),
            paginated_result.total,
        )
        return paginated_result


class ApplicationSerializer:
    """Serializer for application. Can convert to dict, string from application model."""

    HOST_STATUSES = {
        Application.Status.DRAFT: "Draft",
        Application.Status.PAYMENT_DUE: "Payment Due",
        Application.Status.PAID: "Pending Approval",
        Application.Status.AUTO_APPROVED: "Approved",
        Application.Status.PROVISIONALLY_APPROVED: "Approved",
        Application.Status.FULL_REVIEW_APPROVED: "Approved",
        Application.Status.PROVISIONAL_REVIEW: "Approved – Provisional",
        Application.Status.FULL_REVIEW: "Pending Approval",
        Application.Status.PROVISIONALLY_DECLINED: "Declined",
        Application.Status.DECLINED: "Declined",
        Application.Status.NOC_PENDING: "Notice of Consideration",
        Application.Status.NOC_EXPIRED: "Pending Review",
        Application.Status.PROVISIONAL_REVIEW_NOC_PENDING: "Notice of Consideration",
        Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED: "Pending Review",
    }

    HOST_ACTIONS = {Application.Status.PAYMENT_DUE: ["SUBMIT_PAYMENT"]}

    EXAMINER_STATUSES = {
        Application.Status.DRAFT: "Draft",
        Application.Status.PAYMENT_DUE: "Payment Due",
        Application.Status.PAID: "Paid",
        Application.Status.AUTO_APPROVED: "Approved – Automatic",
        Application.Status.PROVISIONALLY_APPROVED: "Approved – Provisional",
        Application.Status.FULL_REVIEW_APPROVED: "Approved – Examined",
        Application.Status.PROVISIONAL_REVIEW: "Provisional Examination",
        Application.Status.FULL_REVIEW: "Full Examination",
        Application.Status.PROVISIONALLY_DECLINED: "Declined - Provisional",
        Application.Status.DECLINED: "Declined",
        Application.Status.NOC_PENDING: "NOC - Pending",
        Application.Status.NOC_EXPIRED: "NOC - Expired",
        Application.Status.PROVISIONAL_REVIEW_NOC_PENDING: "NOC - Pending",
        Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED: "NOC - Expired",
    }

    EXAMINER_ACTIONS = {
        Application.Status.FULL_REVIEW_APPROVED: [],
        Application.Status.FULL_REVIEW: ["APPROVE", "SEND_NOC", "REJECT", "WITHDRAW"],
        Application.Status.NOC_PENDING: ["APPROVE", "REJECT", "WITHDRAW"],
        Application.Status.NOC_EXPIRED: ["APPROVE", "REJECT", "WITHDRAW"],
        Application.Status.PROVISIONAL_REVIEW: ["PROVISIONAL_APPROVE", "SEND_NOC", "REJECT", "WITHDRAW"],
        Application.Status.PROVISIONAL_REVIEW_NOC_PENDING: ["PROVISIONAL_APPROVE", "REJECT", "WITHDRAW"],
        Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED: ["PROVISIONAL_APPROVE", "REJECT", "WITHDRAW"],
        Application.Status.PROVISIONALLY_DECLINED: [],
        Application.Status.DECLINED: ["SET_ASIDE"],
    }

    @staticmethod
    def to_str(application: Application):
        """Return string representation of application model."""
        return str(ApplicationSerializer.to_dict(application))

    @staticmethod
    def to_dict(application: Application) -> dict:
        """Return the application object as a dict."""
        application_dict = copy.deepcopy(application.application_json)
        if not application_dict.get("header", None):
            application_dict["header"] = {}
        application_dict["header"]["applicationNumber"] = application.application_number
        application_dict["header"]["name"] = application.type
        application_dict["header"]["paymentToken"] = application.invoice_id
        application_dict["header"]["paymentStatus"] = application.payment_status_code
        application_dict["header"]["paymentAccount"] = application.payment_account
        application_dict["header"]["status"] = application.status
        application_dict["header"]["isSetAside"] = application.is_set_aside
        has_failure = bool(getattr(application, "has_email_delivery_failure", False))
        application_dict["header"]["hasEmailDeliveryFailure"] = has_failure
        application_dict["header"]["has_email_delivery_failure"] = has_failure
        application_dict["hasEmailDeliveryFailure"] = has_failure
        application_dict["has_email_delivery_failure"] = has_failure
        application_dict["header"]["hostStatus"] = (
            "Pending Review"
            if application.is_set_aside
            else ApplicationSerializer.HOST_STATUSES.get(application.status, "")
        )
        application_dict["header"]["examinerStatus"] = ApplicationSerializer.EXAMINER_STATUSES.get(
            application.status, ""
        )
        application_dict["header"]["hostActions"] = ApplicationSerializer.HOST_ACTIONS.get(application.status, [])

        if application.is_set_aside:
            application_dict["header"]["examinerActions"] = ["APPROVE", "REJECT"]
        else:
            application_dict["header"]["examinerActions"] = ApplicationSerializer.EXAMINER_ACTIONS.get(
                application.status, []
            )
        if application.status == Application.Status.FULL_REVIEW_APPROVED:
            certificates = application.registration.certificates
            if certificates:
                application_dict["header"]["examinerActions"] = []
        application_dict["header"]["applicationDateTime"] = application.application_date.isoformat()
        application_dict["header"]["decisionDate"] = (
            application.decision_date.isoformat() if application.decision_date else None
        )
        application_dict["header"]["submitter"] = {}
        if application.submitter_id:
            application_dict["header"]["submitter"]["username"] = application.submitter.username

            submitter_display_name = ""
            if application.submitter.firstname:
                submitter_display_name = f"{submitter_display_name}{application.submitter.firstname}"
            if application.submitter.lastname:
                submitter_display_name = f"{submitter_display_name} {application.submitter.lastname}"
            application_dict["header"]["submitter"]["displayName"] = submitter_display_name

        application_dict["header"]["assignee"] = {}
        if application.reviewer_id:
            application_dict["header"]["assignee"]["username"] = application.reviewer.username

            reviewer_display_name = ""
            if application.reviewer.firstname:
                reviewer_display_name = f"{reviewer_display_name}{application.reviewer.firstname}"
            if application.reviewer.lastname:
                reviewer_display_name = f"{reviewer_display_name} {application.reviewer.lastname}"
            application_dict["header"]["assignee"]["displayName"] = reviewer_display_name

        application_dict["header"]["decider"] = {}
        if application.decider_id:
            application_dict["header"]["decider"]["username"] = application.decider.username

            decider_display_name = ""
            if application.decider.firstname:
                decider_display_name = f"{decider_display_name}{application.decider.firstname}"
            if application.decider.lastname:
                decider_display_name = f"{decider_display_name} {application.decider.lastname}"
            application_dict["header"]["decider"]["displayName"] = decider_display_name

        application_dict["header"]["isCertificateIssued"] = False
        if application.registration_id:
            application_dict["header"]["registrationId"] = application.registration_id
            application_dict["header"]["registrationStartDate"] = application.registration.start_date.isoformat()
            application_dict["header"]["registrationEndDate"] = application.registration.expiry_date.isoformat()
            application_dict["header"]["registrationStatus"] = application.registration.status.value
            application_dict["header"]["registrationNumber"] = application.registration.registration_number
            application_dict["header"]["isCertificateIssued"] = bool(application.registration.certificates)
            registration_address = None
            if application.registration.rental_property and application.registration.rental_property.address:
                address = application.registration.rental_property.address
                registration_address = {
                    "unitNumber": address.unit_number,
                    "streetNumber": address.street_number,
                    "streetName": address.street_address,
                    "addressLineTwo": address.street_address_additional,
                    "city": address.city,
                    "province": address.province,
                    "country": address.country,
                    "postalCode": address.postal_code,
                    "locationDescription": address.location_description,
                }
            if registration_address:
                application_dict["header"]["registrationAddress"] = registration_address
            if application.registration.noc_status:
                application_dict["header"]["registrationNocStatus"] = application.registration.noc_status.value
        if application.noc:
            application_dict["header"]["nocStartDate"] = application.noc.start_date.strftime("%Y-%m-%d")
            application_dict["header"]["nocEndDate"] = application.noc.end_date.strftime("%Y-%m-%d")
            application_dict["header"]["nocSentDate"] = application.noc.creation_date.isoformat()

        # Set addedOn for registration documents (application-stage docs live only in application_json, not in DB)
        if registration_docs := application_dict.get("registration", {}).get("documents"):
            # First: use stored addedOn or uploadDate so application-stage docs show a date when we have one
            for doc_item in registration_docs:
                doc_item["addedOn"] = doc_item.get("addedOn") or doc_item.get("uploadDate")
            # Then: overwrite with DB (created/added_on) when we have a live registration
            if application.registration and application.registration.documents:
                file_key_to_added_on = {}
                for doc in application.registration.documents:
                    added_on_value = doc.added_on if doc.added_on is not None else getattr(doc, "created", None)
                    if added_on_value is not None:
                        file_key_to_added_on[doc.path] = added_on_value.isoformat()
                for doc_item in registration_docs:
                    file_key = doc_item.get("fileKey")
                    doc_item["addedOn"] = file_key_to_added_on.get(file_key) if file_key else doc_item.get("addedOn")

        return application_dict
