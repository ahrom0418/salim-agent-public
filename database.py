from sqlalchemy import create_engine, Column, Integer, String, Float, Date, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
import os

Base = declarative_base()


class InventoryItem(Base):
    __tablename__ = "inventory"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    name_en = Column(String, nullable=True)
    quantity = Column(Float, default=1)
    unit = Column(String, default="개")
    location = Column(String, default="fridge")
    added_date = Column(Date, default=datetime.now)
    expiry_date = Column(Date, nullable=True)


class MealPlan(Base):
    __tablename__ = "meal_plans"
    id = Column(Integer, primary_key=True)
    week_start = Column(Date, nullable=False)
    plan_json = Column(Text, nullable=False)
    grocery_list_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class Transaction(Base):
    __tablename__ = "transactions"
    id = Column(Integer, primary_key=True)
    date = Column(Date, nullable=False)
    amount = Column(Float, nullable=False)
    store = Column(String, nullable=False)
    category = Column(String, nullable=False)
    description = Column(String, nullable=True)
    card = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


# Database setup
DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_db_path = os.environ.get("SALIM_DB_PATH") or os.path.join(DB_DIR, "salim.db")
DATABASE_URL = f"sqlite:///{_db_path}"


def get_engine():
    os.makedirs(DB_DIR, exist_ok=True)
    return create_engine(DATABASE_URL)


def get_session():
    engine = get_engine()
    Session = sessionmaker(bind=engine)
    return Session()


def init_db():
    engine = get_engine()
    Base.metadata.create_all(engine)
    print("Database initialized: data/salim.db")
