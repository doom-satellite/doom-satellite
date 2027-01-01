// Applies a DeHackEd patch to the engine's thing and frame tables. The engine is built without its own reader, and
// chex.deh is what makes Chex Quest's two common enemies strike only from close by. It does no file access, so that it
// can move into the engine. Message text and cheat codes are read past, since neither changes play.
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "info.h"
#include "sounds.h"

enum { ANY, COUNT, TICS, STATE, SOUND, SPRITE };  // what a value may be
enum { NONE, THING, FRAME, CHEAT };               // the block a line belongs to

typedef struct {
    const char* name;
    size_t at;
    int kind;
} Field;

#define T(name, member, kind) {name, offsetof(mobjinfo_t, member), kind}
#define F(name, member, kind) {name, offsetof(state_t, member), kind}
static const Field thing_fields[] = {
    T("ID #", doomednum, ANY),           T("Initial frame", spawnstate, STATE),     T("Hit points", spawnhealth, COUNT),
    T("First moving frame", seestate, STATE), T("Alert sound", seesound, SOUND),    T("Reaction time", reactiontime, COUNT),
    T("Attack sound", attacksound, SOUND), T("Injury frame", painstate, STATE),     T("Pain chance", painchance, COUNT),
    T("Pain sound", painsound, SOUND),   T("Close attack frame", meleestate, STATE), T("Far attack frame", missilestate, STATE),
    T("Death frame", deathstate, STATE), T("Exploding frame", xdeathstate, STATE),  T("Death sound", deathsound, SOUND),
    T("Speed", speed, COUNT),            T("Width", radius, COUNT),                 T("Height", height, COUNT),
    T("Mass", mass, COUNT),              T("Missile damage", damage, COUNT),        T("Action sound", activesound, SOUND),
    T("Bits", flags, ANY),               T("Respawn frame", raisestate, STATE),     {0, 0, 0},
};
static const Field frame_fields[] = {
    F("Sprite number", sprite, SPRITE), F("Sprite subnumber", frame, ANY), F("Duration", tics, TICS),
    F("Next frame", nextstate, STATE),  F("Unknown 1", misc1, ANY),        F("Unknown 2", misc2, ANY), {0, 0, 0},
};

static int allowed(int kind, long v) {
    const long most[] = {0, 0, 0, NUMSTATES - 1, NUMSFX - 1, NUMSPRITES - 1};
    if (kind == ANY)
        return v >= -2147483647L - 1 && v <= 2147483647L;
    if (kind == COUNT || kind == TICS)
        return v >= (kind == TICS ? -1 : 0) && v <= 2147483647L;
    return v >= 0 && v <= most[kind];
}

// A whole number and nothing after it.
static int number(const char* s, long* v) {
    char* end;
    *v = strtol(s, &end, 10);
    while (*end == ' ')
        end++;
    return end != s && !*end;
}

// Returns 0 when the whole patch was applied, else the number of the first line it cannot apply, with the reason in `why`.
// The tables may then be half changed, so the caller must not go on to play.
int deh_apply(const char* text, size_t size, char* why, size_t why_size) {
    char line[96];
    int block = NONE, lines = 0;
    void* target = 0;
    size_t i = 0;
    while (i < size) {
        size_t n = 0;
        lines++;
        for (; i < size && text[i] != '\n'; i++)
            if (text[i] != '\r' && n < sizeof line)
                line[n++] = text[i];
        i++;  // past the newline
        if (n == sizeof line)
            return snprintf(why, why_size, "line is longer than %d characters", (int)sizeof line - 1), lines;
        while (n && line[n - 1] == ' ')
            n--;
        line[n] = 0;
        long a, b;
        char* eq = strstr(line, " = ");
        if (!n || line[0] == '#' || !strncmp(line, "Patch File for DeHackEd", 23))
            continue;
        if (eq) {
            const Field* f = block == THING ? thing_fields : block == FRAME ? frame_fields : 0;
            *eq = 0;
            if (block == CHEAT || (block == NONE && (!strcmp(line, "Doom version") || !strcmp(line, "Patch format"))))
                continue;
            while (f && f->name && strcmp(f->name, line))
                f++;
            if (!f || !f->name)
                return snprintf(why, why_size, "unknown setting '%s'", line), lines;
            if (!number(eq + 3, &a) || !allowed(f->kind, a))
                return snprintf(why, why_size, "'%s' cannot be '%s'", line, eq + 3), lines;
            *(int*)((char*)target + f->at) = (int)a;
        } else if (!strncmp(line, "Text ", 5)) {
            char* sep = strchr(line + 5, ' ');
            if (!sep || !number(sep + 1, &b) || (*sep = 0, !number(line + 5, &a)) || a < 0 || b < 0 || a > (long)size || b > (long)size)
                return snprintf(why, why_size, "Text needs two lengths"), lines;
            for (a += b; a > 0 && i < size; i++) {  // the old text then the new, counted without carriage returns
                a -= text[i] != '\r';
                lines += text[i] == '\n';
            }
            if (a)
                return snprintf(why, why_size, "Text runs past the end of the patch"), lines;
            block = NONE;
        } else {
            char* name = strchr(line, ' ');
            if (name)
                *name++ = 0;
            char* note = name ? strchr(name, ' ') : 0;  // "Thing 2 (Zombieman)"
            if (note)
                *note = 0;
            block = !strcmp(line, "Thing") ? THING : !strcmp(line, "Frame") ? FRAME : !strcmp(line, "Cheat") ? CHEAT : NONE;
            if (block == NONE || !name || !number(name, &a))
                return snprintf(why, why_size, "unknown block '%s'", line), lines;
            if (block == THING && (a < 1 || a > NUMMOBJTYPES))  // things count from 1
                return snprintf(why, why_size, "there is no thing %ld", a), lines;
            if (block == FRAME && (a < 0 || a >= NUMSTATES))
                return snprintf(why, why_size, "there is no frame %ld", a), lines;
            target = block == THING ? (void*)&mobjinfo[a - 1] : (void*)&states[a];
        }
    }
    return 0;
}
