# 🏏 CricPulse-Engine — IPL Analytics REST API

> **Built end-to-end by [Mohd Hamza Shaikh](https://github.com/ShaikhHamza104)** — High-speed **FastAPI + DuckDB + Parquet** analytics API over **1,243 IPL matches & 295,732 deliveries (2008–2026)**.
>
> 🌐 **Live API:** [cricpulse-engine.onrender.com](https://cricpulse-engine.onrender.com) | 📚 **Swagger Docs:** [/docs](https://cricpulse-engine.onrender.com/docs) | 🔑 **Get Free API Key:** [CricPulse-Portal](https://cricpulse-portal.onrender.com) ([Repo](https://github.com/ShaikhHamza104/CricPulse-Portal))

[![CI](https://github.com/ShaikhHamza104/CricPulse-Engine/actions/workflows/ci.yml/badge.svg)](https://github.com/ShaikhHamza104/CricPulse-Engine/actions/workflows/ci.yml)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-blue.svg?logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![DuckDB](https://img.shields.io/badge/DuckDB-OLAP-FFF000.svg?logo=duckdb&logoColor=black)](https://duckdb.org)
[![Tests](https://img.shields.io/badge/Tests-132%20Passed-brightgreen.svg)](tests/)
[![Flake8](https://img.shields.io/badge/Flake8-0%20Issues-brightgreen.svg)](.flake8)
[![Mypy](https://img.shields.io/badge/Mypy-0%20Errors-brightgreen.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 📌 What Is It?
The **Data & Analytics Plane** of CricPulse: a columnar OLAP backend engineered from scratch to turn raw ball-by-ball IPL JSON data into clean, rate-limited, Swagger-documented REST endpoints.

## 🔍 Problem & Market Gaps
* **Noisy telemetry:** Raw Cricsheet JSONs break on Super Overs, wides, retired batters, and franchise renames (`RCB`, `DC`, `PBKS`).
* **Broken cricket math:** Naive scripts output invalid overs (`10.6`), count Super Overs in Cap races, and let rain-shortened games skew venue par scores.
* **Cloud & access gaps:** Pandas crashes 512 MB RAM tiers, paid cricket APIs gate historical stats behind paywalls, and public CSVs lack live REST APIs or production auth.

## 🛠️ Engineering Approach (Built 100% End-to-End by Mohd Hamza Shaikh)
```
Cricsheet JSON (1,243 Matches) ─▶ ETL ─▶ Bronze/Silver Parquet (DuckDB) ─▶ Security Middleware ─▶ FastAPI
```
* **Sub-30ms Columnar OLAP:** Bronze/Silver **DuckDB + Apache Parquet** tables run ball-by-ball aggregations in `<30ms` inside Render's 512 MB limit.
* **Strict Cricket Invariants:** Formats overs strictly as `(balls // 6) + ((balls % 6) / 10.0)`, excludes wides/Super Overs from Cap logic, and computes venue par only on completed innings (`>= 19` overs or `10` wickets).
* **Production Middleware Stack:** Real-time `X-API-Key` validation via [CricPulse-Portal](https://cricpulse-portal.onrender.com) (`X-Internal-Secret`), tier-aware sliding rate limiter (`60`/`300`/`1200` req/min), reverse-proxy `X-Forwarded-For` (`NUM_PROXIES`), OWASP headers, `X-Request-ID`, and `X-Process-Time`.
* **2-Service Control + Data Plane:** Pairs my hand-built `CricPulse-Engine` with **[CricPulse-Portal](https://github.com/ShaikhHamza104/CricPulse-Portal)** (prompt-engineered using **CampusX Prompt Engineering**, then audited and hardened by me).

## 💡 Why Use CricPulse & Recruiter Highlights
| Area | What Makes It Stand Out |
|---|---|
| **Data Scale** | **1,243 matches & 295,732 deliveries (2008–2026)** cleaned via Medallion ETL |
| **Quality Gates** | **110 / 110 `pytest` tests** (`171` across ecosystem), **0 Flake8**, **0 Mypy errors**, GitHub Actions CI |
| **Production Security** | Real-time key revocation check, sliding-window rate limiter, proxy-safe IP parsing, OWASP headers |
| **Developer Experience** | Free `cric_live_...` API keys, Swagger `/docs`, and live Docker deployment on Render |

---

## 🧭 Key API Endpoints
> **Auth:** Pass a free `cric_live_...` key from [CricPulse-Portal](https://cricpulse-portal.onrender.com/accounts/signup/) in `X-API-Key` *(first cold hit on Render Free tier takes ~30–60s)*.

* **Matches:** `GET /api/v1/matches`, `GET /api/v1/matches/{match_id}`, `GET /api/v1/matches/seasons`
* **Players:** `GET /api/v1/players?search=Kohli`, `GET /api/v1/players/{player_id}`
* **Analytics:** `GET /api/v1/analytics/head-to-head`, `toss-impact`, `venue`, `orange-cap`, `purple-cap`
* **Health:** `GET /health`, `GET /db-health`

## ⚡ Quickstart & Checks
```bash
git clone https://github.com/ShaikhHamza104/CricPulse-Engine.git && cd CricPulse-Engine
uv sync
uv run uvicorn src.ipl_analytics.main:app --reload --port 8000

# Verify tests, types & lint
uv run pytest tests/ -v && uv run mypy src tests && uv run --with flake8 flake8 --count
```
Docker support included via multi-stage [Dockerfile](Dockerfile) (`docker build -t ipl-analytics-api .`).

---

## 👨‍💻 Author & License
**Mohd Hamza Shaikh** · [@ShaikhHamza104](https://github.com/ShaikhHamza104)  
MIT License · Data via [Cricsheet](https://cricsheet.org/) (ODbL).
