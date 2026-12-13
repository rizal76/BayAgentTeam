"""Compile a workflow file into a LangGraph graph (LLD 4)."""
from __future__ import annotations

from collections import defaultdict

from langgraph.graph import END, START, StateGraph

from ..core.config import WorkflowConfig
from ..core.models import TicketState
from ..nodes.builtin import NODES
from ..plugins import extra_nodes


def node_registry() -> dict:
    return {**NODES, **{k: (v() if isinstance(v, type) else v) for k, v in extra_nodes().items()}}


def compile_workflow(wf: WorkflowConfig, ctx, checkpointer):
    reg = node_registry()
    g = StateGraph(TicketState)
    for name, spec in wf.nodes.items():
        node = reg[spec.use]

        def fn(state, node=node, spec=spec, name=name):
            with ctx.ports.tracer.span(f"node:{name}", project=ctx.project.name, run=ctx.current_run):
                return node.run(state, ctx, spec)

        g.add_node(name, fn)
    g.add_edge(START, wf.start)
    by_src = defaultdict(list)
    for e in wf.edges:
        by_src[e.from_].append(e)
    end = lambda x: END if x == "END" else x  # noqa: E731
    for src, edges in by_src.items():
        node, spec = reg[wf.nodes[src].use], wf.nodes[src]
        targets = {e.when: end(e.to) for e in edges if e.when}
        if targets:
            g.add_conditional_edges(src, lambda s, node=node, spec=spec: node.outcome(s, ctx, spec), targets)
        else:
            g.add_edge(src, end(edges[0].to))
    return g.compile(checkpointer=checkpointer)
