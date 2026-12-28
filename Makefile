.PHONY: setup start test lint format ingest input investigate repair ci corpus-check corpus-record \
	grader-check grader-record judge-label judge-run judge-report \
	suite suite-mock experiment experiment-save experiment-report

INPUT ?= var/run-input.json
MODEL ?=
DRY_RUN ?=
EVENTS ?= ../incident-lab/var/events.jsonl
RUN_ID ?=
RELEASE ?=
ROUTE ?= /api/search
REPOSITORY ?=
CASE ?=
CASES ?=
SPLIT ?= dev
REPEATS ?= 1
ATTEMPTS ?=
MODEL_CALLS ?=
MINUTES ?=
IMAGE ?= incident-agent:suite
NAME ?=
CANDIDATE ?=
FROM ?=

# Файл .env необязателен: в контейнере и CI переменные приходят из окружения.
ENV_FILE := $(if $(wildcard .env),--env-file .env)
RUN := uv run --frozen
EVENT_FILTERS = $(if $(RUN_ID),--run-id "$(RUN_ID)") $(if $(RELEASE),--release "$(RELEASE)")

setup:
	uv sync --frozen

start:
	$(RUN) $(ENV_FILE) python -m evals.serve

test:
	$(RUN) pytest

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format:
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

ingest:
	$(RUN) incident-agent ingest --events "$(EVENTS)" $(EVENT_FILTERS)

# Вход для последнего события маршрута: make input REPOSITORY=LOGIN/incident-lab
input:
	$(RUN) incident-agent input --events "$(EVENTS)" $(EVENT_FILTERS) --route "$(ROUTE)" --repository "$(REPOSITORY)" --output "$(INPUT)"

# Фаза берётся из имени цели, поле phase во входном файле менять не нужно.
investigate repair ci:
	$(RUN) $(ENV_FILE) incident-agent run --phase $@ --input "$(INPUT)" $(if $(MODEL),--model "$(MODEL)") $(if $(DRY_RUN),--dry-run)

# Корпус описан в evals/README.md. Платная модель и ключи этим целям не нужны.
corpus-check:
	$(RUN) python -m evals.check $(if $(CASE),--case "$(CASE)")

corpus-record:
	$(RUN) python -m evals.record "$(NAME)"

# Проверка грейдера на правильных и испорченных результатах. Читает публичный GitHub API.
grader-check:
	$(RUN) python -m evals.grader_check

grader-record:
	$(RUN) python -m evals.grader_check --record

# Калибровка судьи: ручная оценка, затем платный запуск судьи и сравнение.
judge-label:
	$(RUN) python -m evals.judge_label

judge-run:
	$(RUN) $(ENV_FILE) python -m evals.judge_check --run

judge-report:
	$(RUN) python -m evals.judge_check

# Повторы случаев корпуса. suite вызывает платную модель, каждая попытка идёт в своём контейнере.
SUITE = python -m evals.run_suite --split "$(SPLIT)" --repeats "$(REPEATS)" \
	$(foreach name,$(CASES),--case "$(name)") $(if $(ATTEMPTS),--max-attempts "$(ATTEMPTS)") \
	$(if $(MODEL_CALLS),--max-model-calls "$(MODEL_CALLS)") $(if $(MINUTES),--max-minutes "$(MINUTES)")

suite:
	docker build --quiet --tag "$(IMAGE)" .
	$(RUN) $(ENV_FILE) $(SUITE) --image "$(IMAGE)"

# Раннер на подставной модели: без ключей, в показатель качества не входит.
suite-mock: CASES = candidate-one-product candidate-first-line
suite-mock:
	$(RUN) $(SUITE)

# Версии агента описаны в evals/experiments. Модель платная, образ собирается из базового коммита.
experiment:
	$(RUN) $(ENV_FILE) $(SUITE) --candidate "$(CANDIDATE)"

experiment-save:
	$(RUN) python -m evals.experiment --save "$(FROM)"

experiment-report:
	$(RUN) python -m evals.experiment
