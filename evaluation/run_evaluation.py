"""Evaluate the DHV review set offline or against configured Chroma/Ollama."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Mapping

from langchain_core.documents import Document

from src.chatbot.evidence import _clean_context_text
from src.chatbot.multi_issue import _retrieval_subplan_for_issue
from src.chatbot.rag_chain import ask_chatbot
from src.chatbot.chat_service import ChatService
from src.chatbot.query_analysis import ConversationState, analyze_question, route_question
from src.config.settings import Settings, settings
from src.ingestion.embeddings import resolve_embedding_config
from src.ingestion.loader import load_verified_documents
from src.ingestion.splitter import split_documents
from src.retrieval.retriever import DHVRetriever

from .evaluator import (
    DATASET_DIR,
    EvaluationCase,
    evaluate_answers,
    evaluate_intents,
    evaluate_retrieval,
    load_cases,
    validate_dataset,
    score_answer_case,
    aggregate_answer_metrics,
    aggregate_retrieval_metrics,
)


_TOKEN_RE = re.compile(r"\d[\d.,]*|[A-Za-zÀ-ỹĐđ]+", re.UNICODE)


def _fold(value: object) -> str:
    return " ".join(_TOKEN_RE.findall(str(value or "").casefold()))


def _where_matches(metadata: Mapping[str, object], where: Mapping[str, object]) -> bool:
    for key, value in where.items():
        if key == "$and":
            if not all(_where_matches(metadata, item) for item in value):
                return False
        elif key == "$or":
            if not any(_where_matches(metadata, item) for item in value):
                return False
        elif isinstance(value, Mapping):
            for operator, operand in value.items():
                if operator == "$eq" and metadata.get(key) != operand:
                    return False
                if operator == "$in" and metadata.get(key) not in operand:
                    return False
                if operator not in {"$eq", "$in"}:
                    raise ValueError(f"Unsupported offline metadata operator: {operator}")
        elif metadata.get(key) != value:
            return False
    return True


class OfflineCorpusStore:
    """Chroma-shaped read-only adapter for reproducible offline evaluation.

    The production retriever still owns filtering, BM25, dense-rank fusion and
    audit creation. This adapter only supplies the verified processed corpus and
    avoids requiring Ollama during a deterministic evaluation run.
    """

    chunks: tuple[Document, ...] = ()
    embedding_config = resolve_embedding_config(settings_obj=settings)

    class Collection:
        def count(self) -> int:
            return len(OfflineCorpusStore.chunks)

    _collection = Collection()
    _collection.metadata = {
        "embedding_backend": embedding_config.backend,
        "embedding_model": embedding_config.model,
        "embedding_dimension": 3,
    }

    def __init__(self, **_: object) -> None:
        pass

    def _filtered(self, where: Mapping[str, object]) -> list[Document]:
        return [document for document in self.chunks if _where_matches(document.metadata, where)]

    def similarity_search(self, query: str, *, k: int, filter: Mapping[str, object]) -> list[Document]:
        query_terms = set(_fold(query).split())
        documents = self._filtered(filter)
        ranked = sorted(
            documents,
            key=lambda document: (
                -len(query_terms & set(_fold(document.page_content).split())),
                str(document.metadata.get("chunk_id") or ""),
            ),
        )
        return ranked[:k]

    def get(self, *, where: Mapping[str, object], include: list[str]) -> dict[str, object]:
        documents = self._filtered(where)
        return {
            "documents": [document.page_content for document in documents],
            "metadatas": [document.metadata for document in documents],
        }


class EvidenceEchoLLM:
    """Offline generation double that returns prompt evidence, never new facts."""

    def generate(self, prompt: str) -> str:
        context_match = re.search(r"<CONTEXT>\n(.*?)\n</CONTEXT>", prompt, re.DOTALL)
        context = context_match.group(1) if context_match else ""
        entities_match = re.search(r"<ENTITIES>\n(.*?)\n</ENTITIES>", prompt, re.DOTALL)
        entities: object = {}
        if entities_match:
            try:
                entities = json.loads(entities_match.group(1))
            except json.JSONDecodeError:
                entities = {}
        if isinstance(entities, Mapping):
            program = str(entities.get("program_name") or "")
            parent = str(entities.get("parent_major") or "")
            if program and parent:
                return f"{program} là chương trình thuộc ngành {parent}."
        intent_match = re.search(r"<INTENT>\n(.*?)\n</INTENT>", prompt, re.DOTALL)
        intent = intent_match.group(1).strip() if intent_match else ""
        if intent == "HOI_LICH_TUYEN_SINH":
            dates = tuple(dict.fromkeys(
                re.findall(r"(?<!\d)\d{1,2}[./-]\d{1,2}[./-]20\d{2}(?!\d)", context)
            ))
            if dates:
                return "Lịch tuyển sinh DHV có các mốc được công bố: " + ", ".join(dates) + "."
        if intent == "TU_VAN_CHON_NGANH":
            interest = str(entities.get("interest") or "").strip() if isinstance(entities, Mapping) else ""
            title_candidates = []
            for title in re.findall(r"Tiêu đề:\s*([^\n]+)", context):
                match = re.search(r"(?:Mô tả ngành|ngành)\s+(.+?)(?:\s+và\s+|\s+-\s+|$)", title, re.IGNORECASE)
                if match:
                    candidate = match.group(1).strip(" .")
                    if candidate and candidate not in title_candidates:
                        title_candidates.append(candidate)
            if interest and title_candidates:
                return (
                    f"Với sở thích {interest}, mình nghiêng về {title_candidates[0]} hơn trong "
                    "các hướng theo dữ liệu DHV đã được kiểm chứng. Gợi ý này chỉ để bạn "
                    "cân nhắc thêm."
                )
        facts_match = re.search(
            r"<STRUCTURED_SCORE_FACTS>\n(.*?)\n</STRUCTURED_SCORE_FACTS>",
            prompt,
            re.DOTALL,
        )
        if facts_match and intent in {
            "HOI_NGUONG_DAU_VAO",
            "HOI_DIEM_TRUNG_TUYEN",
            "HOI_XET_TUYEN_BO_SUNG",
        }:
            try:
                facts = json.loads(facts_match.group(1))
            except json.JSONDecodeError:
                facts = []
            labels = {
                "thpt": "Thi tốt nghiệp THPT",
                "hoc_ba": "Học bạ",
                "dgnl": "ĐGNL",
                "deadline": "Hạn xét tuyển bổ sung",
            }
            lines = []
            for fact in facts if isinstance(facts, list) else []:
                method = str(fact.get("method") or "") if isinstance(fact, Mapping) else ""
                value = str(fact.get("raw_value") or "") if isinstance(fact, Mapping) else ""
                if method in labels:
                    lines.append(f"{labels[method]}: {value}")
            if lines:
                major = str(entities.get("major_name") or "") if isinstance(entities, Mapping) else ""
                prefix = f"{major}: " if major else "Dữ liệu tuyển sinh: "
                return prefix + "; ".join(dict.fromkeys(lines)) + "."
        return _clean_context_text(context) if context else ""


def _retriever(*, settings_obj: Settings = settings) -> DHVRetriever:
    processed = Path(settings_obj.processed_data_dir)
    OfflineCorpusStore.chunks = tuple(split_documents(load_verified_documents(processed).documents))
    embedding_config = resolve_embedding_config(settings_obj=settings_obj)
    OfflineCorpusStore._collection.metadata = {
        "embedding_backend": embedding_config.backend,
        "embedding_model": embedding_config.model,
        "embedding_dimension": 3,
    }

    class OfflineEmbeddings:
        @staticmethod
        def embed_query(_: str) -> list[float]:
            return [0.0, 0.0, 0.0]

    return DHVRetriever(
        settings_obj=settings_obj,
        store_factory=OfflineCorpusStore,
        embedding_factory=lambda **_: OfflineEmbeddings(),
    )


def _retrieve_for_case(
    retriever: DHVRetriever,
    case: EvaluationCase,
    *,
    top_k: int | None = None,
    settings_obj: Settings = settings,
) -> object:
    state = ConversationState.from_value(case.state, default_year=settings_obj.target_year)
    analysis = analyze_question(case.question, state, default_year=settings_obj.target_year)
    plan = route_question(analysis, state, target_year=settings_obj.target_year)
    if not plan.categories or plan.needs_clarification:
        return ()
    if analysis.intent == "MULTI_ISSUE" and plan.subplans:
        groups: list[list[Document]] = []
        retrieval_top_k = max(1, int(top_k or settings_obj.retriever_top_k))
        for subplan in plan.subplans:
            subquery = subplan.issue_question or subplan.retrieval_query
            if not subquery or not subplan.categories or subplan.needs_clarification:
                continue
            retrieval_subplan = _retrieval_subplan_for_issue(subplan)
            result = retriever.retrieve_with_audit(
                subquery,
                categories=subplan.categories,
                retrieval_query=subplan.retrieval_query,
                entity_filters=retrieval_subplan.entity_filters,
                data_roles=subplan.data_roles,
                top_k=retrieval_top_k,
            )
            groups.append(list(getattr(result, "documents", result) or ()))

        # Production retrieves each issue independently. Interleave their ranks
        # so a compound question's global top-k metric gives every issue a turn.
        merged: list[Document] = []
        seen_ids: set[str] = set()
        while len(merged) < retrieval_top_k:
            added = False
            for group in groups:
                if len(merged) >= retrieval_top_k:
                    break
                while group:
                    document = group.pop(0)
                    chunk_id = str(document.metadata.get("chunk_id") or "")
                    identity = chunk_id or f"{document.metadata!r}:{document.page_content}"
                    if identity in seen_ids:
                        continue
                    seen_ids.add(identity)
                    merged.append(document)
                    added = True
                    break
            if not added:
                break
        return merged
    return retriever.retrieve_with_audit(
        case.question,
        categories=plan.categories,
        retrieval_query=plan.retrieval_query,
        entity_filters=plan.entity_filters,
        data_roles=plan.data_roles,
        top_k=top_k,
    )


def run_evaluation(
    split: str = "all",
    *,
    top_k: int = 5,
    settings_obj: Settings = settings,
    dataset_dir: Path = DATASET_DIR,
    backend: str = "offline",
) -> dict[str, object]:
    """Run intent, retrieval and answer contract metrics for one fixed split."""

    dataset_report = validate_dataset(dataset_dir=dataset_dir)
    dataset_hashes = {name: hashlib.sha256((dataset_dir / f"{name}.jsonl").read_bytes()).hexdigest()
                      for name in ("dev", "holdout")}
    cases = load_cases(split, dataset_dir=dataset_dir)
    effective_top_k = max(1, int(top_k))
    if backend not in {"offline", "chroma", "live"}:
        raise ValueError("backend must be offline, chroma or live")
    retriever = _retriever(settings_obj=settings_obj) if backend == "offline" else DHVRetriever(settings_obj=settings_obj)
    llm = None if backend == "live" else EvidenceEchoLLM()
    service = ChatService(settings_obj=settings_obj, retriever=retriever, llm=llm)
    executions: dict[str, tuple[object, EvaluationCase]] = {}

    def execute(case: EvaluationCase) -> tuple[object, EvaluationCase]:
        if case.case_id in executions:
            return executions[case.case_id]
        state = dict(case.state)
        history: list[dict[str, str]] = []
        setup_scores = []
        setup_error = None
        for index, turn in enumerate(case.conversation):
            question = str(turn["question"])
            try:
                result = service.ask(question, conversation_state=state, conversation_history=history, bypass_cache=True)
            except Exception as exc:
                setup_error = f"setup turn {index + 1}: {type(exc).__name__}: {exc}"
                break
            setup_case = EvaluationCase.from_mapping({"id": f"{case.case_id}:setup:{index}", **turn})
            setup_scores.append(score_answer_case(setup_case, result))
            state = dict(result.get("state") or result.get("conversation_state") or {})
            history.extend(({"role": "user", "content": question}, {"role": "assistant", "content": str(result.get("answer") or "")}))
        try:
            result = ({"status": "error", "answer": "", "runtime_error": setup_error} if setup_error else
                      service.ask(case.question, conversation_state=state, conversation_history=history, bypass_cache=True))
        except Exception as exc:
            result = {"status": "error", "answer": "", "runtime_error": f"{type(exc).__name__}: {exc}"}
        result["conversation_setup_passed"] = not setup_error and all(score["answer_correctness"] == 1.0 for score in setup_scores)
        result["conversation_setup_scores"] = setup_scores
        trace = result.get("trace") or {}
        resolved = trace.get("history_resolution", {}).get("resolved_question", case.question)
        effective_case = replace(case, state=state, question=resolved)
        executions[case.case_id] = (result, effective_case)
        if backend == "live" and len(executions) % 10 == 0:
            print(f"Live evaluation: {len(executions)}/{len(cases)} cases", file=sys.stderr, flush=True)
        return result, effective_case

    intent_report = evaluate_intents(
        cases,
        lambda case: str(execute(case)[0].get("trace", {}).get("intent") or analyze_question(
            execute(case)[1].question,
            ConversationState.from_value(execute(case)[1].state, default_year=settings_obj.target_year),
            default_year=settings_obj.target_year,
        ).intent),
    )
    retrieval_report = evaluate_retrieval(
        cases,
        lambda case: _retrieve_for_case(
            retriever,
            execute(case)[1],
            top_k=effective_top_k,
            settings_obj=settings_obj,
        ),
        top_k=effective_top_k,
    )

    def answer_case(case: EvaluationCase) -> object:
        return execute(case)[0]

    answer_report = evaluate_answers(cases, answer_case)
    per_topic = {}
    for topic in sorted({case.topic for case in cases if case.topic}):
        identifiers = {case.case_id for case in cases if case.topic == topic}
        per_topic[topic] = {
            "answer": aggregate_answer_metrics(item for item in answer_report["cases"] if item["case_id"] in identifiers),
            "retrieval": aggregate_retrieval_metrics(item for item in retrieval_report["cases"] if item["case_id"] in identifiers),
            "intent_accuracy": sum(item["correct"] for item in intent_report["cases"] if item["case_id"] in identifiers) / len(identifiers),
        }
    return {
        "dataset": dataset_report,
        "split": split,
        "intent": intent_report,
        "retrieval": retrieval_report,
        "answer": answer_report,
        "per_topic": per_topic,
        "runtime": {"python": sys.version.split()[0], "chat_model": settings_obj.ollama_model,
                    "embedding_backend": settings_obj.embedding_backend, "embedding_model": settings_obj.embedding_model,
                    "packages": {name: importlib.metadata.version(name) for name in ("langchain-core", "chromadb", "ollama")},
                    "dataset_sha256": dataset_hashes},
        "generation_backend": {
            "offline": "deterministic_evidence_echo_for_offline_contract_only",
            "chroma": "real_chroma_with_evidence_echo_no_ollama",
            "live": "configured_ollama_and_chroma",
        }[backend],
        "results": [{"case_id": case.case_id, "topic": case.topic, "question": case.question,
                     "answer": execute(case)[0].get("answer"), "status": execute(case)[0].get("status"),
                     "runtime_error": execute(case)[0].get("runtime_error"),
                     "conversation_setup_passed": execute(case)[0].get("conversation_setup_passed"),
                     "conversation_setup_scores": execute(case)[0].get("conversation_setup_scores", [])} for case in cases],
        "holdout_policy": "fixed_regression_split_not_an_unseen_independent_benchmark",
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "holdout", "all"), default="all")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR / "review_200")
    parser.add_argument("--backend", choices=("offline", "chroma", "live"), default="offline")
    parser.add_argument("--output", type=Path, help="write the complete reproducible report to JSON")
    parser.add_argument("--strict", action="store_true", help="exit nonzero on any wrong answer, wrong intent or runtime error")
    args = parser.parse_args()
    report = run_evaluation(args.split, top_k=args.top_k, dataset_dir=args.dataset_dir, backend=args.backend)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(json.dumps({"split": args.split, "backend": args.backend,
                          **{key: report[key]["metrics"] for key in ("intent", "retrieval", "answer")}}, ensure_ascii=False, indent=2))
    failed = (report["answer"]["errors"] or report["retrieval"]["errors"] or report["intent"]["errors"]
              or report["answer"]["metrics"]["answer_correctness"] < 1.0
              or report["intent"]["metrics"]["accuracy"] < 1.0)
    return 1 if args.strict and failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
