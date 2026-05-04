# Workspace

## Overview

pnpm workspace monorepo using TypeScript + Python Flask ERP application.

## Stack

### ERP Stock Application (Main App — Python Flask)
- **Framework**: Python Flask 3.x
- **Database**: SQLite (fichier `artifacts/erp-stock/stock.db`)
- **Excel**: pandas + openpyxl
- **Charts**: Chart.js (CDN)
- **PDF Export**: reportlab
- **Excel Export**: xlsxwriter
- **Port**: 5000 (workflow: "Start application")
- **Path**: `artifacts/erp-stock/`

### API Server (Node.js — sous-chemin /api)
- **Framework**: Express 5
- **Database**: PostgreSQL + Drizzle ORM
- **Validation**: Zod (`zod/v4`), `drizzle-zod`
- **API codegen**: Orval (from OpenAPI spec)
- **Build**: esbuild (CJS bundle)

## Key Commands

### ERP Flask App
- `cd artifacts/erp-stock && python3 app.py` — lancer l'app Flask
- `cd artifacts/erp-stock && python3 seed_data.py` — insérer données de démo

### API Server (Node)
- `pnpm run typecheck` — full typecheck across all packages
- `pnpm run build` — typecheck + build all packages
- `pnpm --filter @workspace/api-spec run codegen` — regenerate API hooks and Zod schemas from OpenAPI spec
- `pnpm --filter @workspace/db run push` — push DB schema changes (dev only)

## ERP Features
- Dashboard avec graphiques Chart.js
- Import Excel intelligent (colonnes auto-détectées, FIFO)
- Gestion des lots avec traçabilité complète
- Calcul automatique des dates d'expiration
- Alertes stock faible / lot expirant
- Production avec recettes
- Rapports PDF et Excel
- Interface entièrement en français

See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details.
