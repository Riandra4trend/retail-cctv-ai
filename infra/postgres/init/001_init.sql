-- Runs once when the Postgres volume is first created.
-- PostGIS powers the floor-geometry views consumed by PRD 2 (digital twin).
CREATE EXTENSION IF NOT EXISTS postgis;

-- Keycloak keeps its own database on the same server.
CREATE DATABASE keycloak;
