.PHONY: db storage queue up down logs migrate test reset-db pgadmin

storage:
	docker compose up -d seaweedfs

db:
	docker compose up -d db

queue:
	docker compose up -d redis

up:
	docker compose --profile apps up --build -d

down:
	docker compose down

logs:
	docker compose --profile apps logs -f

migrate:
	docker compose exec backend alembic upgrade head

test:
	docker compose exec backend python -m pytest tests

reset-db:
	docker compose down -v
	docker compose up -d db

pgadmin:
	docker compose --profile tools up -d pgadmin
