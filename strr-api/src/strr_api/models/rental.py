"""Registration model."""

# pylint: disable=too-many-lines

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sql_versioning import Versioned
from sqlalchemy import Boolean, Enum, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import joinedload, relationship, selectinload
from sqlalchemy_utils.types.ts_vector import TSVectorType

from strr_api.common.enum import BaseEnum, auto
from strr_api.enums.enum import (
    PropertyType,
    RegistrationNocStatus,
    RegistrationStatus,
    StrataHotelCategory,
    StrrRequirement,
)
from strr_api.models.base_model import BaseModel

from .db import db

# Avoid Circular Import Error
if TYPE_CHECKING:
    from strr_api.models.dataclass import RegistrationSearch

logger = logging.getLogger("api")


class Registration(Versioned, BaseModel):
    """Registration model"""

    class RegistrationType(BaseEnum):
        """Enum of the registration types."""

        HOST = auto()  # pylint: disable=invalid-name
        PLATFORM = auto()  # pylint: disable=invalid-name
        STRATA_HOTEL = auto()  # pylint: disable=invalid-name

    DEFAULT_REGISTRATION_RENEWAL_PERIOD = timedelta(days=365)

    __tablename__ = "registrations"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    registration_type = db.Column(db.String, index=True)
    registration_number = db.Column(db.String, unique=True, index=True)
    sbc_account_id = db.Column(db.Integer, nullable=False, index=True)
    status = db.Column(Enum(RegistrationStatus), nullable=False, index=True)
    start_date = db.Column(db.DateTime, nullable=False)
    expiry_date = db.Column(db.DateTime, nullable=False, index=True)
    updated_date = db.Column(db.DateTime, default=datetime.now, nullable=False)
    cancelled_date = db.Column(db.DateTime, nullable=True)
    is_set_aside = db.Column(Boolean, default=False)
    noc_status = db.Column(Enum(RegistrationNocStatus), nullable=True)
    provisional_extension_applied = db.Column(Boolean, default=False)

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reviewer_id = db.Column("reviewer_id", db.Integer, db.ForeignKey("users.id"), nullable=True)
    decider_id = db.Column("decider_id", db.Integer, db.ForeignKey("users.id"), nullable=True)
    # When decider_id was last set, so a renewal filed after it still counts as awaiting review
    decision_date = db.Column("decision_date", db.DateTime(timezone=True), nullable=True)

    registration_json = db.Column(JSONB, nullable=True)
    registration_tsv = db.Column(
        TSVectorType("registration_json", regconfig="english"),
        db.Computed(
            "jsonb_to_tsvector('english', COALESCE(\"registration_json\", '{}'), '[\"string\"]')", persisted=True
        ),
    )

    user = relationship("User", foreign_keys=[user_id])
    reviewer = relationship(
        "User",
        backref="registration_reviewer",
        foreign_keys=[reviewer_id],
    )
    decider = relationship(
        "User",
        backref="registration_decider",
        foreign_keys=[decider_id],
    )

    certificates = relationship("Certificate", back_populates="registration")
    rental_property = relationship(
        "RentalProperty",
        back_populates="registration",
        uselist=False,
        cascade="all, delete-orphan",
    )
    platform_registration = relationship(
        "PlatformRegistration",
        back_populates="registration",
        uselist=False,
        cascade="all, delete-orphan",
    )
    strata_hotel_registration = relationship(
        "StrataHotelRegistration",
        back_populates="registration",
        uselist=False,
        cascade="all, delete-orphan",
    )
    documents = relationship("Document", back_populates="registration")
    nocs = relationship("RegistrationNoticeOfConsideration", back_populates="registration")
    conditionsOfApproval = relationship("ConditionsOfApproval", back_populates="registration", uselist=False)
    snapshots = relationship("RegistrationSnapshot", back_populates="registration")

    @property
    def has_email_delivery_failure(self) -> bool:
        """Return whether this registration (or any linked application) has any failed email recipient."""
        cached = getattr(self, "_has_email_delivery_failure", None)
        if cached is not None:
            return bool(cached)
        try:
            # pylint: disable=import-outside-toplevel
            from strr_api.models.application import Application
            from strr_api.models.interactions import CustomerInteraction

            return CustomerInteraction.has_registration_email_delivery_failure(self.id, application_model=Application)
        except Exception:  # pylint: disable=broad-exception-caught
            return False

    __table_args__ = (
        db.Index("idx_registration_tsv", registration_tsv, postgresql_using="gin"),
        db.Index(
            "idx_gin_registration_json_path_ops",
            "registration_json",
            postgresql_using="gin",
            postgresql_ops={"registration_json": "jsonb_path_ops"},
        ),
        # Sub-status filtering support: the examiner dashboard filters on
        # noc_status, is_set_aside, and decider_id. Each is highly selective
        # in production (most rows are NULL/false) so partial indexes give us
        # the smallest, fastest indexes possible while still covering the
        # filter paths used in `_collect_sub_status_conditions`.
        db.Index(
            "ix_registrations_noc_status",
            "noc_status",
            postgresql_where=db.text("noc_status IS NOT NULL"),
        ),
        db.Index(
            "ix_registrations_is_set_aside",
            "is_set_aside",
            postgresql_where=db.text("is_set_aside = true"),
        ),
        db.Index("ix_registrations_decider_id", "decider_id"),
        db.Index(
            "ix_registrations_reviewer_id",
            "reviewer_id",
            postgresql_where=db.text("reviewer_id IS NOT NULL"),
        ),
    )

    @classmethod
    def search_registrations(cls, filter_criteria: RegistrationSearch):
        """Returns the registrations matching the search criteria."""
        start_time = time.perf_counter()
        query = cls.query
        query = cls._apply_base_search_filters(query, filter_criteria)
        if filter_criteria.requirements:
            query = cls._filter_by_registration_requirement(filter_criteria.requirements, query)
        local_gov = filter_criteria.local_gov.strip() if filter_criteria.local_gov else None
        if local_gov:
            query = query.join(RentalProperty, Registration.id == RentalProperty.registration_id).filter(
                RentalProperty.jurisdiction.ilike(f"%{local_gov}%")
            )
        query, sub_status_conditions = cls._collect_sub_status_conditions(filter_criteria, query)
        if sub_status_conditions:
            query = query.filter(db.or_(*sub_status_conditions))
        query = cls.apply_serialization_eager_loading(query)
        sort_column = getattr(Registration, filter_criteria.sort_by, Registration.id)
        if filter_criteria.sort_order and filter_criteria.sort_order.lower() == "asc":
            query = query.order_by(sort_column.asc())
        else:
            query = query.order_by(sort_column.desc())
        paginated_result = query.paginate(per_page=filter_criteria.limit, page=filter_criteria.page)
        sql_ms = (time.perf_counter() - start_time) * 1000
        logger.info(
            "Registration.search_registrations sql_query=%.2fms count=%d total=%d",
            sql_ms,
            len(paginated_result.items),
            paginated_result.total,
        )
        return paginated_result

    @classmethod
    def apply_serialization_eager_loading(cls, query):
        """Attach joinedload/selectinload options for RegistrationSerializer to avoid N+1 queries."""
        # pylint: disable=import-outside-toplevel
        from strr_api.models.platforms import Platform, PlatformRegistration, PlatformRepresentative
        from strr_api.models.strata_hotels import (
            StrataHotel,
            StrataHotelBuilding,
            StrataHotelRegistration,
            StrataHotelRepresentative,
        )
        from strr_api.models.user import Contact

        return query.options(
            joinedload(Registration.reviewer),
            joinedload(Registration.decider),
            joinedload(Registration.conditionsOfApproval),
            joinedload(Registration.rental_property).joinedload(RentalProperty.address),
            joinedload(Registration.rental_property)
            .joinedload(RentalProperty.property_manager)
            .joinedload(PropertyManager.primary_contact)
            .joinedload(Contact.address),
            joinedload(Registration.rental_property)
            .joinedload(RentalProperty.property_manager)
            .joinedload(PropertyManager.business_mailing_address),
            joinedload(Registration.rental_property)
            .selectinload(RentalProperty.contacts)
            .joinedload(PropertyContact.contact)
            .joinedload(Contact.address),
            joinedload(Registration.rental_property).selectinload(RentalProperty.property_listings),
            joinedload(Registration.platform_registration)
            .joinedload(PlatformRegistration.platform)
            .joinedload(Platform.mailingAddress),
            joinedload(Registration.platform_registration)
            .joinedload(PlatformRegistration.platform)
            .joinedload(Platform.registered_office_attorney_mailing_address),
            joinedload(Registration.platform_registration)
            .joinedload(PlatformRegistration.platform)
            .selectinload(Platform.representatives)
            .joinedload(PlatformRepresentative.contact)
            .joinedload(Contact.address),
            joinedload(Registration.platform_registration)
            .joinedload(PlatformRegistration.platform)
            .selectinload(Platform.brands),
            joinedload(Registration.strata_hotel_registration)
            .joinedload(StrataHotelRegistration.strata_hotel)
            .joinedload(StrataHotel.mailingAddress),
            joinedload(Registration.strata_hotel_registration)
            .joinedload(StrataHotelRegistration.strata_hotel)
            .joinedload(StrataHotel.registered_office_attorney_mailing_address),
            joinedload(Registration.strata_hotel_registration)
            .joinedload(StrataHotelRegistration.strata_hotel)
            .joinedload(StrataHotel.location),
            joinedload(Registration.strata_hotel_registration)
            .joinedload(StrataHotelRegistration.strata_hotel)
            .selectinload(StrataHotel.representatives)
            .joinedload(StrataHotelRepresentative.contact)
            .joinedload(Contact.address),
            joinedload(Registration.strata_hotel_registration)
            .joinedload(StrataHotelRegistration.strata_hotel)
            .selectinload(StrataHotel.buildings)
            .joinedload(StrataHotelBuilding.address),
            selectinload(Registration.documents),
            selectinload(Registration.nocs),
            selectinload(Registration.snapshots),
        )

    @classmethod
    def _apply_base_search_filters(cls, query, filter_criteria: RegistrationSearch):
        """Apply common registration filters before specialized filters."""
        if filter_criteria.account_id:
            query = query.filter(Registration.sbc_account_id == filter_criteria.account_id)
        search_text = filter_criteria.search_text.strip() if filter_criteria.search_text else None
        if search_text:
            query = query.filter(
                db.or_(
                    Registration.registration_tsv.match(search_text),
                    Registration.registration_number.ilike(f"%{search_text}%"),
                )
            )
        if filter_criteria.statuses:
            query = query.filter(Registration.status.in_(filter_criteria.statuses))
        if filter_criteria.registration_types:
            query = query.filter(Registration.registration_type.in_(filter_criteria.registration_types))
        record_number = filter_criteria.record_number.strip() if filter_criteria.record_number else None
        if record_number:
            query = query.filter(Registration.registration_number.ilike(f"%{record_number}%"))
        assignee = filter_criteria.assignee.strip() if filter_criteria.assignee else None
        if assignee:
            from strr_api.models import User  # pylint: disable=import-outside-toplevel

            query = query.join(User, Registration.reviewer_id == User.id).filter(User.username.ilike(f"%{assignee}%"))
        query = cls.apply_email_failure_filter(query, filter_criteria.has_email_failure)
        return query

    @classmethod
    def apply_email_failure_filter(cls, query, has_email_failure: bool | None):
        """Apply email delivery failure filter expression to a Registration query."""
        if has_email_failure is None:
            return query
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application
        from strr_api.models.interactions import CustomerInteraction

        failure_expr = CustomerInteraction.registration_email_failure_exists_expr(
            Registration.id, application_model=Application
        )
        return query.filter(failure_expr if has_email_failure else ~failure_expr)

    @classmethod
    def _collect_sub_status_conditions(cls, filter_criteria: RegistrationSearch, query):
        """Collect OR conditions for registration sub-status filters using set-based joins."""
        # pylint: disable=import-outside-toplevel
        from strr_api.enums.enum import ApplicationType
        from strr_api.models.application import Application

        sub_status_conditions = []
        needs_review_renew = bool(filter_criteria.approval_methods) or filter_criteria.review_renew is True
        needs_latest_app = needs_review_renew or bool(filter_criteria.noc_statuses)
        needs_renewal_regs = bool(filter_criteria.approval_methods) and filter_criteria.examiner_reviewed is not True

        # The latest filed application per registration: always built, but only joined when a filter uses it
        latest_app = (
            select(
                Application.registration_id.label("registration_id"),
                Application.status.label("status"),
                Application.decider_id.label("decider_id"),
            )
            .where(Application.registration_id.isnot(None), cls._application_filed_condition())
            .distinct(Application.registration_id)
            .order_by(Application.registration_id, Application.application_date.desc(), Application.id.desc())
            .subquery("latest_app")
        )
        if needs_latest_app:
            query = query.outerjoin(latest_app, latest_app.c.registration_id == Registration.id)

        renewal_regs = None
        if needs_renewal_regs:
            renewal_regs = (
                select(Application.registration_id.label("registration_id"))
                .where(
                    Application.registration_id.isnot(None),
                    Application.type == ApplicationType.RENEWAL.value,
                    cls._application_filed_condition(),
                )
                .distinct()
                .subquery("renewal_regs")
            )
            query = query.outerjoin(renewal_regs, renewal_regs.c.registration_id == Registration.id)

        # Built once and shared: the Approved filter excludes the rows that the Review Renew filter selects.
        review_renew_condition = None
        if needs_review_renew:
            query, review_renew_condition = cls._review_renew_condition(query, latest_app)

        if filter_criteria.approval_methods:
            sub_status_conditions.append(
                cls._approval_method_condition(
                    filter_criteria.approval_methods,
                    filter_criteria.examiner_reviewed,
                    latest_app=latest_app,
                    renewal_regs=renewal_regs,
                    review_renew_condition=review_renew_condition,
                )
            )
        if filter_criteria.noc_statuses:
            sub_status_conditions.append(cls._noc_status_condition(filter_criteria.noc_statuses, latest_app))
        if filter_criteria.is_set_aside is True:
            sub_status_conditions.append(Registration.is_set_aside == db.true())
        if filter_criteria.review_renew is True:
            sub_status_conditions.append(review_renew_condition)
        return query, sub_status_conditions

    @classmethod
    def _latest_application_field_subquery(cls, application_model, application_field):
        """Select a field from the latest application for each registration."""
        return (
            select(application_field)
            .where(application_model.registration_id == Registration.id, cls._application_filed_condition())
            .order_by(application_model.application_date.desc())
            .limit(1)
            .scalar_subquery()
        )

    @classmethod
    def _host_condition_bl_or_pr(cls, application_model):
        """BL+PR selected: records with BL true or PR true."""
        bl_true = (
            application_model.application_json["registration"]["strRequirements"]["isBusinessLicenceRequired"].astext
            == "true"
        )
        pr_true = (
            application_model.application_json["registration"]["strRequirements"]["isPrincipalResidenceRequired"].astext
            == "true"
        )
        return db.exists().where(
            db.and_(
                application_model.registration_id == Registration.id,
                db.or_(bl_true, pr_true),
            )
        )

    @classmethod
    def _host_condition_no_req(cls):
        """No requirements - STRAA exempt or both BL and PR not required."""
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application

        return db.or_(
            db.exists().where(
                db.and_(
                    RentalProperty.registration_id == Registration.id,
                    RentalProperty.strr_exempt == db.true(),
                )
            ),
            db.exists().where(
                db.and_(
                    Application.registration_id == Registration.id,
                    db.or_(
                        Application.application_json["registration"]["strRequirements"]["isStraaExempt"].astext
                        == "true",
                        db.and_(
                            Application.application_json["registration"]["strRequirements"][
                                "isBusinessLicenceRequired"
                            ].astext
                            == "false",
                            Application.application_json["registration"]["strRequirements"][
                                "isPrincipalResidenceRequired"
                            ].astext
                            == "false",
                        ),
                    ),
                )
            ),
        )

    @classmethod
    def _strata_condition_no_pr(cls, application_model, strata_hotel_model, strata_hotel_registration_model):
        """Strata Hotel MULTI_UNIT_NON_PR category."""
        return db.or_(
            db.exists().where(
                db.and_(
                    strata_hotel_registration_model.registration_id == Registration.id,
                    strata_hotel_registration_model.strata_hotel_id == strata_hotel_model.id,
                    strata_hotel_model.category == StrataHotelCategory.MULTI_UNIT_NON_PR,
                )
            ),
            db.exists().where(
                db.and_(
                    application_model.registration_id == Registration.id,
                    application_model.application_json["registration"]["strataHotelDetails"]["category"].astext
                    == "MULTI_UNIT_NON_PR",
                )
            ),
        )

    @classmethod
    def _strata_condition_pr(cls, application_model, strata_hotel_model, strata_hotel_registration_model):
        """Strata Hotel FULL_SERVICE or POST_DECEMBER_2023 category."""
        return db.or_(
            db.exists().where(
                db.and_(
                    strata_hotel_registration_model.registration_id == Registration.id,
                    strata_hotel_registration_model.strata_hotel_id == strata_hotel_model.id,
                    db.or_(
                        strata_hotel_model.category == StrataHotelCategory.FULL_SERVICE,
                        strata_hotel_model.category == StrataHotelCategory.POST_DECEMBER_2023,
                    ),
                )
            ),
            db.exists().where(
                db.and_(
                    application_model.registration_id == Registration.id,
                    db.or_(
                        application_model.application_json["registration"]["strataHotelDetails"]["category"].astext
                        == "FULL_SERVICE",
                        application_model.application_json["registration"]["strataHotelDetails"]["category"].astext
                        == "POST_DECEMBER_2023",
                    ),
                )
            ),
        )

    @classmethod
    def _handle_bl_pr_requirement(cls, req: str, requirement: list[str], host_conditions: list):
        """If req is BL+PR or PR (when both selected), handle and return True; else False."""
        if req == StrrRequirement.BL.value and StrrRequirement.PR.value in requirement:
            # pylint: disable=import-outside-toplevel
            from strr_api.models.application import Application

            host_conditions.append(cls._host_condition_bl_or_pr(Application))
            return True
        if req == StrrRequirement.PR.value and StrrRequirement.BL.value in requirement:
            return True
        return False

    @classmethod
    def _condition_for_requirement(
        cls,
        req: str,
        pr_exempt_mapping: dict,
        platform_req_mapping: dict,
        application_model,
        platform_registration_model,
        platform_model,
        strata_hotel_model,
        strata_hotel_registration_model,
    ):
        """Return (condition, 'host'|'platform'|'strata') for req, or (None, None) if not handled."""
        if req == StrrRequirement.BL.value:
            return (
                db.exists().where(
                    db.and_(
                        application_model.registration_id == Registration.id,
                        application_model.application_json["registration"]["strRequirements"][
                            "isBusinessLicenceRequired"
                        ].astext
                        == "true",
                    )
                ),
                "host",
            )
        if req == StrrRequirement.PR.value:
            return (
                db.exists().where(
                    db.and_(
                        application_model.registration_id == Registration.id,
                        application_model.application_json["registration"]["strRequirements"][
                            "isPrincipalResidenceRequired"
                        ].astext
                        == "true",
                    )
                ),
                "host",
            )
        if req == StrrRequirement.PROHIBITED.value:
            return (
                db.exists().where(
                    db.and_(
                        application_model.registration_id == Registration.id,
                        application_model.application_json["registration"]["strRequirements"]["isStrProhibited"].astext
                        == "true",
                    )
                ),
                "host",
            )
        if req == StrrRequirement.NO_REQ.value:
            return (cls._host_condition_no_req(), "host")
        if req in pr_exempt_mapping:
            return (
                db.exists().where(
                    db.and_(
                        RentalProperty.registration_id == Registration.id,
                        RentalProperty.pr_exempt_reason == pr_exempt_mapping[req],
                    )
                ),
                "host",
            )
        if req in platform_req_mapping:
            return (
                db.exists().where(
                    db.and_(
                        platform_registration_model.registration_id == Registration.id,
                        platform_registration_model.platform_id == platform_model.id,
                        platform_model.listing_size == platform_req_mapping[req],
                    )
                ),
                "platform",
            )
        if req == StrrRequirement.STRATA_NO_PR.value:
            return (
                cls._strata_condition_no_pr(application_model, strata_hotel_model, strata_hotel_registration_model),
                "strata",
            )
        if req == StrrRequirement.STRATA_PR.value:
            return (
                cls._strata_condition_pr(application_model, strata_hotel_model, strata_hotel_registration_model),
                "strata",
            )
        return (None, None)

    @classmethod
    def _collect_registration_requirement_conditions(cls, requirement: list[str]):
        """Build host, platform, and strata condition lists from requirement filters."""
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application
        from strr_api.models.platforms import Platform, PlatformRegistration
        from strr_api.models.strata_hotels import StrataHotel, StrataHotelRegistration

        pr_exempt_mapping = {
            StrrRequirement.PR_EXEMPT_STRATA_HOTEL.value: "STRATA_HOTEL",
            StrrRequirement.PR_EXEMPT_FARM_LAND.value: "FARM_LAND",
            StrrRequirement.PR_EXEMPT_FRACTIONAL_OWNERSHIP.value: "FRACTIONAL_OWNERSHIP",
        }
        platform_req_mapping = {
            StrrRequirement.PLATFORM_MAJOR.value: "THOUSAND_AND_ABOVE",
            StrrRequirement.PLATFORM_MEDIUM.value: "BETWEEN_250_AND_999",
            StrrRequirement.PLATFORM_MINOR.value: "LESS_THAN_250",
        }

        host_conditions = []
        platform_conditions = []
        strata_conditions = []

        for req in requirement:
            if cls._handle_bl_pr_requirement(req, requirement, host_conditions):
                continue
            cond, kind = cls._condition_for_requirement(
                req,
                pr_exempt_mapping,
                platform_req_mapping,
                Application,
                PlatformRegistration,
                Platform,
                StrataHotel,
                StrataHotelRegistration,
            )
            if cond is None:
                continue
            if kind == "host":
                host_conditions.append(cond)
            elif kind == "platform":
                platform_conditions.append(cond)
            else:
                strata_conditions.append(cond)

        return host_conditions, platform_conditions, strata_conditions

    @classmethod
    def _filter_by_registration_requirement(cls, requirement: list[str], query):
        """Filter query by requirements.

        Since registration_json is often null, we query the actual related tables:
        - For HOST: RentalProperty table and Application.application_json for strRequirements
        - For PLATFORM: Platform table via PlatformRegistration
        - For STRATA_HOTEL: StrataHotel table via StrataHotelRegistration

        Grouping logic matches Application model:
        - Host conditions are ANDed together
        - Platform conditions are ANDed together
        - Strata conditions are ANDed together
        - Then the groups are ORed together
        """
        if not requirement:
            return query

        host_list, platform_list, strata_list = cls._collect_registration_requirement_conditions(requirement)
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
    def _approval_method_condition(  # pylint: disable=too-many-arguments
        cls,
        approval_methods: list[str],
        examiner_reviewed: bool | None = None,
        latest_app=None,
        renewal_regs=None,
        review_renew_condition=None,
    ):
        """Build SQL condition for filtering by latest application status and review state.

        The conditions match the examiner dashboard's row labels, so a row is only returned by the filter that has
        its label:
        - Approved (examiner_reviewed=True): AUTO_APPROVED/FULL_REVIEW_APPROVED, or provisional with a decision
        - Review (examiner_reviewed=False): provisional with no decision and no filed renewal
        - both (examiner_reviewed=None): either of the above
        Review Renew takes precedence over Approved, so registrations matching review_renew_condition are left out of
        the approved conditions. Review needs no such exclusion: a registration with a filed renewal never matches it.
        """
        from strr_api.models.application import Application

        latest_app_status = (
            latest_app.c.status
            if latest_app is not None
            else cls._latest_application_field_subquery(Application, Application.status)
        )
        latest_app_decider = (
            latest_app.c.decider_id
            if latest_app is not None
            else cls._latest_application_field_subquery(Application, Application.decider_id)
        )

        # Review state can be represented by either:
        # - registration level decision (newer flow)
        # - latest application level decision (legacy flow)
        reviewed_condition = db.or_(
            Registration.decider_id.isnot(None),
            latest_app_decider.isnot(None),
        )
        not_reviewed_condition = db.and_(
            Registration.decider_id.is_(None),
            latest_app_decider.is_(None),
        )
        no_renewal_condition = (
            renewal_regs.c.registration_id.is_(None)
            if renewal_regs is not None
            else db.not_(cls._has_renewal_filed_condition())
        )
        not_review_renew_condition = (
            db.not_(review_renew_condition) if review_renew_condition is not None else db.true()
        )

        # examinerReviewed only applies to provisional workflow statuses.
        provisional_statuses = {
            Application.Status.PROVISIONALLY_APPROVED.value,
            Application.Status.PROVISIONAL_REVIEW.value,
        }
        provisional_approval_methods = [status for status in approval_methods if status in provisional_statuses]
        terminal_approval_methods = [status for status in approval_methods if status not in provisional_statuses]

        filter_conditions = []
        if terminal_approval_methods:
            # AUTO_APPROVED/FULL_REVIEW_APPROVED are approved regardless of decider.
            filter_conditions.append(
                db.and_(latest_app_status.in_(terminal_approval_methods), not_review_renew_condition)
            )

        if provisional_approval_methods:
            provisional_status_condition = latest_app_status.in_(provisional_approval_methods)
            if examiner_reviewed is not False:
                filter_conditions.append(
                    db.and_(provisional_status_condition, reviewed_condition, not_review_renew_condition)
                )
            if examiner_reviewed is not True:
                filter_conditions.append(
                    db.and_(provisional_status_condition, not_reviewed_condition, no_renewal_condition)
                )

        if not filter_conditions:
            return db.false()
        return db.or_(*filter_conditions)

    @classmethod
    def _review_renew_condition(cls, query, latest_app):
        """Join the renewals awaiting review and return the query with the SQL condition for them.

        A registration matches when all are true:
        - one of its renewals is in the provisional review queue with no decision
        - no examiner decision on the registration was made on or after the latest such renewal was submitted
        - neither it nor its latest filed application has an NOC, which puts it in the NOC queue instead

        `latest_app` is the latest filed application per registration, which the caller joins to the query.

        Each provisionally approved renewal needs its own review, so a decision made before the renewal was submitted,
        such as last year's review or the approval of the original application, doesn't count. A decision made after
        the latest renewal awaiting review covers any older one too.

        The renewals are looked for among all of the registration's renewals, not only its latest application, so a
        newer renewal (even a draft) doesn't hide an older one that still awaits review.
        """
        # pylint: disable=import-outside-toplevel
        from strr_api.enums.enum import ApplicationType
        from strr_api.models.application import Application

        pending_renewal_regs = (
            select(
                Application.registration_id.label("registration_id"),
                db.func.max(db.func.coalesce(Application.payment_completion_date, Application.application_date)).label(
                    "submitted"
                ),
            )
            .where(
                Application.registration_id.isnot(None),
                Application.type == ApplicationType.RENEWAL.value,
                Application.status.in_(
                    [
                        Application.Status.PROVISIONALLY_APPROVED.value,
                        Application.Status.PROVISIONAL_REVIEW.value,
                    ]
                ),
                Application.decider_id.is_(None),
            )
            .group_by(Application.registration_id)
            .subquery("pending_renewal_regs")
        )
        query = query.outerjoin(pending_renewal_regs, pending_renewal_regs.c.registration_id == Registration.id)
        return query, db.and_(
            pending_renewal_regs.c.registration_id.isnot(None),
            Registration.noc_status.is_(None),
            db.or_(
                latest_app.c.status.is_(None),
                latest_app.c.status.notin_(
                    [
                        Application.Status.PROVISIONAL_REVIEW_NOC_PENDING.value,
                        Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED.value,
                    ]
                ),
            ),
            db.or_(
                Registration.decider_id.is_(None),
                Registration.decision_date.is_(None),
                Registration.decision_date < pending_renewal_regs.c.submitted,
            ),
        )

    @classmethod
    def _noc_status_condition(cls, noc_statuses: list[str], latest_app):
        """Build SQL condition for the NOC filter.

        A registration matches when the registration itself has one of the NOC statuses, or when its latest filed
        application, such as a renewal awaiting provisional review, has the matching application NOC status.
        `latest_app` is the latest filed application per registration, which the caller joins to the query.
        """
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application

        application_noc_statuses = {
            RegistrationNocStatus.NOC_PENDING.value: Application.Status.PROVISIONAL_REVIEW_NOC_PENDING.value,
            RegistrationNocStatus.NOC_EXPIRED.value: Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED.value,
        }
        matching_application_statuses = [
            application_noc_statuses[status] for status in noc_statuses if status in application_noc_statuses
        ]
        return db.or_(
            Registration.noc_status.in_(noc_statuses),
            latest_app.c.status.in_(matching_application_statuses),
        )

    @classmethod
    def _has_renewal_filed_condition(cls):
        """Return SQL condition indicating the registration has a filed renewal."""
        # pylint: disable=import-outside-toplevel
        from strr_api.enums.enum import ApplicationType
        from strr_api.models.application import Application

        return db.exists().where(
            db.and_(
                Application.registration_id == Registration.id,
                Application.type == ApplicationType.RENEWAL.value,
                cls._application_filed_condition(),
            )
        )

    @classmethod
    def _application_filed_condition(cls):
        """Return SQL condition indicating an application has been filed, that is, it's no longer a draft or unpaid.

        The sub-status filters ignore unfiled applications, so a host starting a renewal doesn't change which
        queue the registration is in.
        """
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application

        return Application.status.notin_(
            [
                Application.Status.DRAFT.value,
                Application.Status.PAYMENT_DUE.value,
            ]
        )


class RentalProperty(Versioned, BaseModel):
    """Rental Property"""

    class RentalUnitSpaceType(BaseEnum):
        """Enum of rental unit space type."""

        ENTIRE_HOME = auto()  # pylint: disable=invalid-name
        SHARED_ACCOMMODATION = auto()  # pylint: disable=invalid-name

    class RentalSpaceOption(BaseEnum):
        """Enum of rental space option."""

        DIFFERENT_PROPERTY = auto()  # pylint: disable=invalid-name
        SEPARATE_UNIT_SAME_PROPERTY = auto()  # pylint: disable=invalid-name
        PRIMARY_RESIDENCE_OR_SHARED_SPACE = auto()  # pylint: disable=invalid-name

    class HostResidence(BaseEnum):
        """Enum of host residence option."""

        SAME_UNIT = auto()  # pylint: disable=invalid-name
        ANOTHER_UNIT = auto()  # pylint: disable=invalid-name

    class HostType(BaseEnum):
        """Enum of host type."""

        OWNER = auto()  # pylint: disable=invalid-name
        FRIEND_RELATIVE = auto()  # pylint: disable=invalid-name
        LONG_TERM_TENANT = auto()  # pylint: disable=invalid-name

    class OwnershipType(BaseEnum):
        """Ownership Type."""

        OWN = auto()  # pylint: disable=invalid-name
        RENT = auto()  # pylint: disable=invalid-name
        CO_OWN = auto()  # pylint: disable=invalid-name
        OTHER = auto()  # pylint: disable=invalid-name

    __tablename__ = "rental_properties"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nickname = db.Column(db.String, nullable=True)
    parcel_identifier = db.Column(db.String, nullable=True)
    local_business_licence = db.Column(db.String, nullable=True)
    local_business_licence_expiry_date = db.Column(db.Date, nullable=True)
    bl_exempt_reason = db.Column(db.String, nullable=True)
    property_type = db.Column(Enum(PropertyType), nullable=False)
    ownership_type = db.Column(db.Enum(OwnershipType), nullable=True)
    is_principal_residence = db.Column(db.Boolean, nullable=False, default=False)
    rental_act_accepted = db.Column(db.Boolean, nullable=False, default=False)
    pr_exempt_reason = db.Column(db.String, nullable=True)
    service_provider = db.Column(db.String, nullable=True)
    space_type = db.Column(db.Enum(RentalUnitSpaceType), nullable=True)
    host_residence = db.Column(db.Enum(HostResidence), nullable=True)
    rental_space_option = db.Column(db.Enum(RentalSpaceOption), nullable=True)
    is_unit_on_principal_residence_property = db.Column(db.Boolean, nullable=True)
    host_type = db.Column(db.Enum(HostType), nullable=True)
    number_of_rooms_for_rent = db.Column(db.Integer, nullable=True)
    strata_hotel_registration_number = db.Column(db.String, nullable=True)
    strata_hotel_category = db.Column(Enum(StrataHotelCategory), nullable=True, index=True)
    pr_required = db.Column(db.Boolean, nullable=True, index=True)
    bl_required = db.Column(db.Boolean, nullable=True, index=True)
    jurisdiction = db.Column(db.String, nullable=True, index=True)
    strr_exempt = db.Column(db.Boolean, nullable=True)

    address_id = db.Column(db.Integer, db.ForeignKey("addresses.id"), nullable=False)
    registration_id = db.Column(db.Integer, db.ForeignKey("registrations.id"), nullable=False)
    property_manager_id = db.Column(db.Integer, db.ForeignKey("property_manager.id"), nullable=True)

    address = relationship("Address", foreign_keys=[address_id], back_populates="rental_properties_address")
    registration = relationship("Registration", foreign_keys=[registration_id], back_populates="rental_property")
    property_manager = relationship(
        "PropertyManager", foreign_keys=[property_manager_id], back_populates="rental_property"
    )

    contacts = relationship("PropertyContact", cascade="all, delete-orphan")
    property_listings = relationship("PropertyListing", cascade="all, delete-orphan")


class PropertyManager(Versioned, BaseModel):
    """Property Manager"""

    class PropertyManagerType(BaseEnum):
        """Enum of property manager types."""

        INDIVIDUAL = auto()  # pylint: disable=invalid-name
        BUSINESS = auto()  # pylint: disable=invalid-name

    __tablename__ = "property_manager"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    property_manager_type = db.Column(db.Enum(PropertyManagerType))

    business_legal_name = db.Column(db.String(250), nullable=True)
    business_number = db.Column(db.String(100), nullable=True)
    business_mailing_address_id = db.Column(db.Integer, db.ForeignKey("addresses.id"))

    primary_contact_id = db.Column(db.Integer, db.ForeignKey("contacts.id"))

    business_mailing_address = relationship("Address", foreign_keys=[business_mailing_address_id])
    primary_contact = relationship("Contact", foreign_keys=[primary_contact_id])

    rental_property = relationship("RentalProperty", back_populates="property_manager", uselist=False)


class PropertyContact(Versioned, BaseModel):
    """Property Contacts"""

    class ContactType(BaseEnum):
        """Enum of host types."""

        INDIVIDUAL = auto()  # pylint: disable=invalid-name
        BUSINESS = auto()  # pylint: disable=invalid-name

    __tablename__ = "property_contacts"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    is_primary = db.Column(db.Boolean, nullable=False, default=False)
    contact_type = db.Column(db.Enum(ContactType), default=ContactType.INDIVIDUAL)
    business_legal_name = db.Column(db.String(1000), nullable=True)

    contact_id = db.Column(db.Integer, db.ForeignKey("contacts.id"), nullable=False)
    property_id = db.Column(db.Integer, db.ForeignKey("rental_properties.id"), nullable=False)

    contact = relationship("Contact", foreign_keys=[contact_id])
    property = relationship("RentalProperty", back_populates="contacts")


class PropertyListing(Versioned, BaseModel):
    """Platform Listings"""

    __tablename__ = "property_listings"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    platform = db.Column(db.String, nullable=True)
    url = db.Column(db.String, nullable=False)
    type = db.Column(db.String, nullable=True)

    property_id = db.Column(db.Integer, db.ForeignKey("rental_properties.id"), nullable=False)

    property = relationship("RentalProperty", back_populates="property_listings")


class Document(Versioned, BaseModel):
    """Document model."""

    class DocumentType(BaseEnum):
        """Enum of the document types."""

        LESS_THAN_250 = auto()  # pylint: disable=invalid-name
        BETWEEN_250_AND_999 = auto()  # pylint: disable=invalid-name
        THOUSAND_AND_ABOVE = auto()  # pylint: disable=invalid-name
        BC_DRIVERS_LICENSE = auto()  # pylint: disable=invalid-name
        PROPERTY_ASSESSMENT_NOTICE = auto()  # pylint: disable=invalid-name
        SPEC_TAX_CONFIRMATION = auto()  # pylint: disable=invalid-name
        HOG_DECLARATION = auto()  # pylint: disable=invalid-name
        ICBC_CERTIFICATE_OF_INSURANCE = auto()  # pylint: disable=invalid-name
        HOME_INSURANCE_SUMMARY = auto()  # pylint: disable=invalid-name
        PROPERTY_TAX_NOTICE = auto()  # pylint: disable=invalid-name
        UTILITY_BILL = auto()  # pylint: disable=invalid-name
        GOVT_OR_CROWN_CORP_OFFICIAL_NOTICE = auto()  # pylint: disable=invalid-name
        TENANCY_AGREEMENT = auto()  # pylint: disable=invalid-name
        RENT_RECEIPT_OR_BANK_STATEMENT = auto()  # pylint: disable=invalid-name
        LOCAL_GOVT_BUSINESS_LICENSE = auto()  # pylint: disable=invalid-name
        OTHERS = auto()  # pylint: disable=invalid-name
        STRATA_HOTEL_DOCUMENTATION = auto()  # pylint: disable=invalid-name
        FRACTIONAL_OWNERSHIP_AGREEMENT = auto()  # pylint: disable=invalid-name
        BCSC = auto()  # pylint: disable=invalid-name
        COMBINED_BCSC_LICENSE = auto()  # pylint: disable=invalid-name
        PROPERTY_TITLE_WITH_FRACTIONAL_OWNERSHIP = auto()  # pylint: disable=invalid-name
        TITLE_CERTIFICATE_OR_SEARCH = auto()  # pylint: disable=invalid-name
        SPECULATION_VACANCY_TAX_DECLARATION = auto()  # pylint: disable=invalid-name
        HOME_OWNER_GRANT_APPROVAL = auto()  # pylint: disable=invalid-name
        NOTARIZED_REAL_ESTATE_DOC = auto()  # pylint: disable=invalid-name
        PROPERTY_TRANSFER_TAX_RETURN = auto()  # pylint: disable=invalid-name
        AFFIDAVIT_PRINCIPAL_RESIDENCE = auto()  # pylint: disable=invalid-name
        ASSESSMENT_ACT_NOTICE = auto()  # pylint: disable=invalid-name
        MORTGAGE_STATEMENT_OR_SAVINGS_DOC = auto()  # pylint: disable=invalid-name

    __tablename__ = "documents"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    file_name = db.Column(db.String, nullable=False)
    file_type = db.Column(db.String, nullable=False)  # e.g., 'application/pdf', 'image/jpeg', etc.
    path = db.Column(db.String, nullable=False)
    document_type = db.Column("document_type", db.Enum(DocumentType), default=DocumentType.OTHERS, index=True)
    added_on = db.Column(db.DateTime(timezone=True), nullable=True)
    parsed_data = db.Column("parsed_data", JSONB, nullable=True)
    parsing_error = db.Column("parsing_error", JSONB, nullable=True)

    registration_id = db.Column(db.Integer, db.ForeignKey("registrations.id"), nullable=False)
    registration = relationship("Registration", foreign_keys=[registration_id], back_populates="documents")
