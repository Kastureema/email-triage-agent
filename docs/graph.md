# Workflow graph

Generated from the real code with `python3 -m app.cli --mermaid`. Dotted arrows are conditional edges.

```mermaid
graph TD;
	__start__([<p>__start__</p>]):::first
	triage(triage)
	drafting(drafting)
	review(review)
	finalize(finalize)
	approval(approval)
	execute(execute)
	__end__([<p>__end__</p>]):::last
	__start__ --> triage;
	approval -.-> __end__;
	approval -.-> execute;
	drafting -.-> finalize;
	drafting -.-> review;
	finalize --> approval;
	review --> finalize;
	triage -.-> drafting;
	triage -.-> review;
	execute --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
