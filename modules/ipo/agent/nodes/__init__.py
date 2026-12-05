"""Graph nodes. Each is a function state -> partial state update. Nodes that
call an LLM return a private '_usage' list which graph.py folds into the trace."""
