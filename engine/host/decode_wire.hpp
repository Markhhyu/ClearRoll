// decode_wire.hpp -- the persisted half-frame pair settings (camelCase, the
// `.spektra.json` hole schema) translated once into the flat host decode wire
// (snake_case). Lifted out of session_handlers.cpp so the mapping can be
// unit-tested without an engine, a GPU or a database.
//
// WP-3I: every decode capability is forwarded here as well, otherwise a pair
// hole would silently ignore a manual lens choice, the independent lens
// sub-switches or the DNG opcode switch even though an ordinary frame honours
// them. Unknown sub-keys are forwarded unchanged so `decode_options()` can
// reject them (an unknown option is never silently dropped).
#pragma once

#include "rpc_common.hpp"

namespace spkhost::app {

spk::Json pair_decode_wire(const spk::Json& settings);

}  // namespace spkhost::app
