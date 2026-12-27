// Procedurally drawn portrait. No external resources.
function portrait(wide, reverse) {
  const box = wide ? '-375 0 1350 900' : '0 0 600 900';
  const colors = {
    air: ['#81afab','#fae9bb','#4f765e'], hair: ['#a76737','#472b24','#211c21'],
    skin: ['#ef9b69','#ffdfad','#c06550'], neck: ['#822e21','#d97657','#f2c798'],
    linen: ['#969f87','#fffdea','#c8c9ae'],
  };
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${box}" width="${wide ? 1350 : 600}" height="900">
  <defs>
  ${Object.entries(colors).map(([id,c])=>`<linearGradient id="${id}" x2="${['air','neck'].includes(id) ? 0 : 1}" y2=".5"><stop stop-color="${c[0]}"/><stop offset=".48" stop-color="${c[1]}"/><stop offset="1" stop-color="${c[2]}"/></linearGradient>`).join('')}
  <radialGradient id="blush"><stop stop-color="#df503c" stop-opacity=".58"/><stop offset="1" stop-color="#e87651" stop-opacity="0"/></radialGradient>
  <filter id="blur" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="18"/></filter>
  <filter id="grain"><feTurbulence type="fractalNoise" baseFrequency=".72" numOctaves="2"/><feColorMatrix type="saturate" values="0"/></filter>
  </defs>
  <rect x="-400" width="1400" height="900" fill="url(#air)"/>
  <g filter="url(#blur)">
    <path d="M-450 380Q30 455 216 319T1000 362V576H-450" fill="#a9b9a2"/>
    <path d="M-410 443Q500 480 1040 425V690H-410" fill="#63968b"/>
    <path d="M-450 609Q-40 538 139 649T1000 523V940H-450" fill="#4a613d"/>
    <path d="M-500 -100H48Q170 100 21 269T-317 632H-500M1050 -80H658Q510 158 568 295T790 502H1050" fill="#344e3c"/>
    ${Array.from({length:62},(_,i)=>`<circle cx="${i*193%1370-380}" cy="${i*113%800}" r="${15+i*53%80}" fill="${['#ced47e','#fffcd3','#9ab080','#fce1ad'][i%4]}" opacity="${.15+i%5*.09}"/>`).join('')}
  </g>
  <g transform="${reverse ? 'translate(600) scale(-1 1)' : ''}">
  <path d="M136 363Q96 313 105 250C85 158 107 100 187 81Q237 59 269 110C331 95 463 101 492 244C521 400 388 420 479 564Q493 593 544 620C386 609 415 492 361 513L168 486Z" fill="url(#hair)"/>
  <path d="M69 921L74 704Q74 658 131 620L226 546Q259 512 232 421L380 363Q360 515 406 544L539 636Q614 684 645 916Z" fill="url(#neck)"/>
  <path d="M358 391C330 497 272 532 223 566L234 466Z" fill="#9c4434" opacity=".65"/>
  <path d="M229 163C177 181 154 248 161 286Q168 311 151 334L131 365Q126 375 150 380L142 401L148 412Q145 428 158 433Q153 477 194 478Q273 479 342 403L388 312Q388 204 321 171Q269 146 229 163Z" fill="url(#skin)"/>
  <path d="M172 304Q175 298 176 326L148 363L162 371L183 365L180 374L154 381Q127 377 130 367Z" fill="#bd6345" opacity=".4"/>
  <ellipse cx="247" cy="357" rx="78" ry="60" fill="url(#blush)"/>
  <path d="M150 381Q163 379 168 374Q185 376 184 368Q174 369 170 371Z" fill="#98463a"/>
  <path d="M185 277Q212 249 267 272Q216 257 185 284Z" fill="#573125"/>
  <path d="M185 306Q213 281 248 303Q216 292 185 306" fill="#b35844"/>
  <path d="M184 311Q211 290 246 309Q222 326 184 311" fill="#f6e2c1"/>
  <ellipse cx="208" cy="309" rx="11" ry="10" fill="#472d20"/><circle cx="205" cy="309" r="6" fill="#201819"/><circle cx="211" cy="306" r="2.2" fill="#fff2c9"/>
  <path d="M181 314Q203 288 243 304L258 300L247 309Q211 295 181 314M192 315Q221 328 245 309Q225 325 192 315" fill="#3b2120"/>
  <path d="M142 402Q153 390 160 396Q177 390 195 399L153 405Z" fill="#ac3934"/>
  <path d="M146 405Q170 407 195 399Q161 436 146 405" fill="#cf5442"/>
  <path d="M143 404Q167 402 196 398" stroke="#722827" stroke-width="2"/>
  <path d="M156 411l13 -1" stroke="#ffc19a" stroke-width="2"/>
  <path d="M307 391Q252 466 183 476Q269 469 336 405L361 372" fill="#ba5440" opacity=".44"/>
  <path d="M318 315C368 262 386 335 351 365Q342 382 325 379Z" fill="#de8f67"/>
  <path d="M334 327Q370 301 351 350Q337 347 341 365" fill="none" stroke="#b45743" stroke-width="5"/>
  <circle cx="338" cy="375" r="7" fill="#fff2c2"/><ellipse cx="340" cy="398" rx="10" ry="22" fill="none" stroke="#ffd78a" stroke-width="3"/>
  <path d="M122 294Q79 186 226 128Q467 65 459 261Q460 338 377 420Q419 366 374 302Q345 272 317 341Q339 245 232 191Q148 223 122 294" fill="url(#hair)"/>
  <path d="M258 150C230 238 110 178 100 337C80 468 39 491 11 483Q110 469 108 341C105 248 201 264 258 150M224 181Q155 270 216 352Q158 293 224 181M269 155Q354 243 298 368Q359 321 269 155" fill="#48251e"/>
  <path d="M233 169C114 214 214 437 47 496M163 243C189 320 88 383 108 451M254 178Q358 302 256 465M329 372Q279 511 365 571M94 250Q33 124 203 89M233 129Q419 48 487 229" fill="none" stroke="#793c26"/>
  <path d="M190 589L223 618L363 551L378 493Q430 533 486 557L489 584Q592 594 634 696L670 930H19L50 719Q51 655 132 621Z" fill="url(#linen)"/>
  <path d="M227 614L256 780L311 630L381 543L319 563Z" fill="#d07a52"/>
  <path d="M215 605L140 669L142 610L179 570Z" fill="#fffbdb"/>
  <path d="M374 517Q326 589 275 648L490 584L403 542M476 598Q326 628 271 832L267 894Q308 663 476 598" fill="#9ea892"/>
  <path d="M377 498L292 628Q389 577 492 575L428 537Z" fill="#fff8d9"/>
  <path d="M526 636Q448 657 437 821L405 901M251 766Q192 672 194 622M78 716L116 897" fill="none" stroke="#a4ac93" stroke-width="8" opacity=".5"/>
  <g fill="#fcffe7" stroke="#bdbda4" stroke-width="2"><circle cx="261" cy="802" r="8"/><circle cx="256" cy="878" r="8"/></g>
  <g filter="url(#blur)" opacity=".8"><path d="M-80 730Q142 715 205 998H-80M670 574Q433 807 531 943H700" fill="#73863e"/><circle cx="43" cy="854" r="66" fill="#ffce53"/><circle cx="556" cy="738" r="45" fill="#fffac8"/></g>
  </g>
  <rect x="-400" width="1400" height="900" opacity=".14" filter="url(#grain)"/>
  </svg>`;
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
}
