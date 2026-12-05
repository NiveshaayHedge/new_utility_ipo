from sqlalchemy import Column, Integer, Text, Date, TIMESTAMP, UniqueConstraint

from database import Base


class CompanyReport(Base):
    __tablename__ = 'company_reports'
    __table_args__ = (
        UniqueConstraint('report_date', 'company', name='company_reports_report_date_company_key'),
        {'schema': 'ipo'},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    report_date = Column(Date)
    company = Column(Text)
    link = Column(Text)
    type = Column(Text)
    analyst = Column(Text)
    research_pdf = Column(Text)
    admin_decision = Column(Text)
    admin_comment = Column(Text)
    analyst_view = Column(Text)
    analyst_decision = Column(Text)
    atc = Column(Text)
    financials = Column(Text)
    ipo_released_status = Column(Text)


class UpcomingDrhpMainboard(Base):
    __tablename__ = 'upcoming_drhp_mainboard'
    __table_args__ = (
        # No primary key on this table in the source schema; SQLAlchemy
        # requires one in the ORM mapping. We synthesise a composite primary
        # key here for ORM use only (DB-side it remains as-is, untouched).
        {'schema': 'ipo'},
    )

    # Use company + scraped_at as a composite PK in the ORM only.
    company = Column(Text, primary_key=True)
    scraped_at = Column(TIMESTAMP(timezone=True), primary_key=True)

    offer_type = Column(Text)
    sale_type = Column(Text)
    drhp_filing_date = Column(Date)
    sebi_approval_date = Column(Date)
    estimated_issue_size = Column(Text)
    exchange = Column(Text)
    c_1st_lead_manager = Column(Text)
    industry = Column(Text)
    compare = Column(Text)
