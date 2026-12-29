/* For tests on Windows, linked into the decoders of third_party/radiosonde: standard input and output carry bytes there, not text. */
#ifdef _WIN32
#include <stdio.h>
#include <fcntl.h>
#include <io.h>
__attribute__((constructor)) static void bytes(void)
{
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
}
#else
typedef int nothing;
#endif
