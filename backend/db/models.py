from sqlalchemy import Column, String, Integer, DateTime, Boolean, ForeignKey, JSON
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .database import Base

class User(Base):
    __tablename__ = "users"
    
    id = Column(String, primary_key=True, index=True) # UUID string
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    schema_name = Column(String, unique=True, nullable=False) # e.g., "u_12345"
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    datasources = relationship("Datasource", back_populates="user", cascade="all, delete-orphan")


class Datasource(Base):
    __tablename__ = "datasources"
    
    id = Column(String, primary_key=True, index=True) # UUID string
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    table_count = Column(Integer, default=0)
    row_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="datasources")
    query_runs = relationship("QueryRun", back_populates="datasource", cascade="all, delete-orphan")


class QueryRun(Base):
    __tablename__ = "query_runs"
    
    id = Column(String, primary_key=True, index=True) # UUID string
    datasource_id = Column(String, ForeignKey("datasources.id"), nullable=False)
    question = Column(String, nullable=False)
    status = Column(String, nullable=False) # running, done, error
    final_sql = Column(String, nullable=True)
    results = Column(JSON, nullable=True) # stores columns, rows, explanation, metrics
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    datasource = relationship("Datasource", back_populates="query_runs")

class TableEmbedding(Base):
    __tablename__ = "table_embeddings"

    id = Column(String, primary_key=True, index=True)
    datasource_id = Column(String, ForeignKey("datasources.id"), nullable=False)
    table_name = Column(String, nullable=False)
    description = Column(String, nullable=False)
    embedding = Column(Vector(384)) # all-MiniLM-L6-v2 outputs 384 dims
    
    datasource = relationship("Datasource")
