import { useId } from "react";

interface Props {
  species: "dog" | "cat";
  size?: number;
  title?: string;
}

/** Editorial portrait illustrations: a golden retriever puppy (sage) and a grey-and-white cat (sand). */
export function PetPortrait({ species, size = 64, title }: Props) {
  const uid = useId().replace(/:/g, "");
  return (
    <svg
      className={`portrait portrait-${species}`}
      viewBox="0 0 120 120"
      width={size}
      height={size}
      role="img"
      aria-label={title ?? (species === "dog" ? "Golden retriever puppy portrait" : "Grey and white cat portrait")}
      data-testid="portrait"
    >
      <defs>
        <clipPath id={`clip-${uid}`}>
          <circle cx="60" cy="60" r="60" />
        </clipPath>
        <radialGradient id={`bg-${uid}`} cx="0.35" cy="0.3" r="0.9">
          <stop offset="0" stopColor={species === "dog" ? "#E7F0E4" : "#F7EEDF"} />
          <stop offset="1" stopColor={species === "dog" ? "#C9DCC6" : "#E8D6B9"} />
        </radialGradient>
        <linearGradient id={`fur-${uid}`} x1="0.2" y1="0" x2="0.8" y2="1">
          {species === "dog" ? (
            <>
              <stop offset="0" stopColor="#F2C47A" />
              <stop offset="0.55" stopColor="#E4A754" />
              <stop offset="1" stopColor="#C98835" />
            </>
          ) : (
            <>
              <stop offset="0" stopColor="#AEB4BC" />
              <stop offset="0.6" stopColor="#8E959E" />
              <stop offset="1" stopColor="#737A83" />
            </>
          )}
        </linearGradient>
        <linearGradient id={`ear-${uid}`} x1="0" y1="0" x2="0" y2="1">
          {species === "dog" ? (
            <>
              <stop offset="0" stopColor="#CF8E3F" />
              <stop offset="1" stopColor="#A86B2A" />
            </>
          ) : (
            <>
              <stop offset="0" stopColor="#9AA1AA" />
              <stop offset="1" stopColor="#7C838C" />
            </>
          )}
        </linearGradient>
        <radialGradient id={`muzzle-${uid}`} cx="0.5" cy="0.35" r="0.7">
          <stop offset="0" stopColor={species === "dog" ? "#FCEBCB" : "#FFFFFF"} />
          <stop offset="1" stopColor={species === "dog" ? "#F1D29C" : "#ECE9E4"} />
        </radialGradient>
      </defs>

      <g clipPath={`url(#clip-${uid})`}>
        <rect width="120" height="120" fill={`url(#bg-${uid})`} />
        {species === "dog" ? <Dog uid={uid} /> : <Cat uid={uid} />}
      </g>
    </svg>
  );
}

function Dog({ uid }: { uid: string }) {
  return (
    <g>
      {/* shoulders and chest */}
      <path d="M22 124 C24 104 36 92 60 92 C84 92 96 104 98 124 Z" fill={`url(#fur-${uid})`} />
      <path d="M46 124 C46 108 52 98 60 98 C68 98 74 108 74 124 Z" fill="#F6DCAA" opacity="0.9" />
      <path d="M52 104 C55 110 57 114 60 118 M68 104 C65 110 63 114 60 118" stroke="#E0B472" strokeWidth="1.4" fill="none" strokeLinecap="round" />
      {/* collar */}
      <path d="M38 90 C50 97 70 97 82 90 L83 96 C70 103 50 103 37 96 Z" fill="#0B5D51" />
      <path d="M38 90 C50 97 70 97 82 90" stroke="#2A8A79" strokeWidth="1.2" fill="none" />
      <circle cx="60" cy="102" r="4.6" fill="#E9B949" stroke="#C79A2E" strokeWidth="1" />
      <circle cx="58.8" cy="100.8" r="1.2" fill="#FFF3C9" />

      {/* ears behind head */}
      <path d="M41 40 C27 40 19 56 22 74 C24 85 34 86 39 77 C43 68 44 54 49 45 Z" fill={`url(#ear-${uid})`} />
      <path d="M79 40 C93 40 101 56 98 74 C96 85 86 86 81 77 C77 68 76 54 71 45 Z" fill={`url(#ear-${uid})`} />

      {/* head */}
      <path d="M60 28 C79 28 88 43 88 58 C88 76 76 89 60 89 C44 89 32 76 32 58 C32 43 41 28 60 28 Z" fill={`url(#fur-${uid})`} />
      {/* soft crown shading and tuft */}
      <path d="M44 36 C50 30 70 30 76 36 C70 34 50 34 44 36 Z" fill="#F7D79A" opacity="0.7" />
      <path d="M55 30 C56 25 60 24 62 27 C63 25 66 25 66 29" stroke="#D99C4A" strokeWidth="1.6" fill="none" strokeLinecap="round" />
      {/* ear fold highlight */}
      <path d="M42 44 C34 50 30 60 31 70" stroke="#E7AE5F" strokeWidth="1.4" fill="none" strokeLinecap="round" opacity="0.8" />
      <path d="M78 44 C86 50 90 60 89 70" stroke="#E7AE5F" strokeWidth="1.4" fill="none" strokeLinecap="round" opacity="0.8" />

      {/* brows */}
      <path d="M44 48 C46 45.5 50 45 52.5 46.5" stroke="#C4843A" strokeWidth="1.6" fill="none" strokeLinecap="round" />
      <path d="M67.5 46.5 C70 45 74 45.5 76 48" stroke="#C4843A" strokeWidth="1.6" fill="none" strokeLinecap="round" />
      {/* eyes */}
      <ellipse cx="49" cy="55" rx="4.2" ry="4.6" fill="#2B1D15" />
      <ellipse cx="71" cy="55" rx="4.2" ry="4.6" fill="#2B1D15" />
      <circle cx="50.4" cy="53.4" r="1.5" fill="#FFFFFF" />
      <circle cx="72.4" cy="53.4" r="1.5" fill="#FFFFFF" />
      <circle cx="47.8" cy="57" r="0.6" fill="#FFFFFF" opacity="0.7" />
      <circle cx="69.8" cy="57" r="0.6" fill="#FFFFFF" opacity="0.7" />

      {/* muzzle */}
      <path d="M60 58 C71 58 77 64 77 71 C77 79 69 83 60 83 C51 83 43 79 43 71 C43 64 49 58 60 58 Z" fill={`url(#muzzle-${uid})`} />
      {/* cheeks */}
      <ellipse cx="40" cy="70" rx="5" ry="3" fill="#E88F7A" opacity="0.28" />
      <ellipse cx="80" cy="70" rx="5" ry="3" fill="#E88F7A" opacity="0.28" />
      {/* nose */}
      <path d="M53.5 64 C53.5 60.8 66.5 60.8 66.5 64 C66.5 67.6 62.4 70 60 70 C57.6 70 53.5 67.6 53.5 64 Z" fill="#3A2820" />
      <ellipse cx="57.6" cy="62.9" rx="2.2" ry="1.1" fill="#8A6A5A" opacity="0.8" />
      {/* mouth + tongue */}
      <path d="M60 70 V73.5" stroke="#3A2820" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M57 75.2 C57 80.5 63 80.5 63 75.2 Z" fill="#E7848A" />
      <path d="M60 75.6 V78.2" stroke="#C9646C" strokeWidth="0.9" strokeLinecap="round" />
      <path d="M51.5 72.5 C54 76 58 75.5 60 73.5 C62 75.5 66 76 68.5 72.5" stroke="#3A2820" strokeWidth="1.5" fill="none" strokeLinecap="round" />
      {/* whisker dots */}
      <circle cx="51" cy="68" r="0.7" fill="#C9A06A" />
      <circle cx="53" cy="70.5" r="0.7" fill="#C9A06A" />
      <circle cx="69" cy="68" r="0.7" fill="#C9A06A" />
      <circle cx="67" cy="70.5" r="0.7" fill="#C9A06A" />
    </g>
  );
}

function Cat({ uid }: { uid: string }) {
  return (
    <g>
      {/* shoulders, white bib */}
      <path d="M20 124 C22 104 36 93 60 93 C84 93 98 104 100 124 Z" fill={`url(#fur-${uid})`} />
      <path d="M42 124 C42 106 50 96 60 96 C70 96 78 106 78 124 Z" fill="#F8F6F2" />
      {/* collar + bell */}
      <path d="M38 89 C50 96 70 96 82 89 L83 94.5 C70 101.5 50 101.5 37 94.5 Z" fill="#D8734F" />
      <circle cx="60" cy="100" r="4.4" fill="#E9B949" stroke="#C79A2E" strokeWidth="1" />
      <path d="M57.4 100.6 H62.6" stroke="#9E7A22" strokeWidth="0.9" strokeLinecap="round" />
      <circle cx="58.9" cy="98.8" r="1.1" fill="#FFF3C9" />

      {/* ears */}
      <path d="M33 56 L35 20 C36 18 38 18 40 19 L58 37 Z" fill={`url(#fur-${uid})`} />
      <path d="M87 56 L85 20 C84 18 82 18 80 19 L62 37 Z" fill={`url(#fur-${uid})`} />
      <path d="M37.5 48 L38.6 26 L52 38.5 Z" fill="#E9B7B1" />
      <path d="M82.5 48 L81.4 26 L68 38.5 Z" fill="#E9B7B1" />
      <path d="M39 30 L42 36 M81 30 L78 36" stroke="#F6E6E2" strokeWidth="1" strokeLinecap="round" opacity="0.8" />

      {/* head */}
      <path d="M60 34 C80 34 92 48 92 64 C92 80 78 89 60 89 C42 89 28 80 28 64 C28 48 40 34 60 34 Z" fill={`url(#fur-${uid})`} />
      {/* tabby forehead marks */}
      <path d="M60 36 V45" stroke="#6E757E" strokeWidth="2" strokeLinecap="round" />
      <path d="M54 37.5 C55 41 55.5 43 57 45" stroke="#6E757E" strokeWidth="1.8" fill="none" strokeLinecap="round" />
      <path d="M66 37.5 C65 41 64.5 43 63 45" stroke="#6E757E" strokeWidth="1.8" fill="none" strokeLinecap="round" />
      <path d="M31 62 C35 61 38 62 40 63.5 M30.5 68 C34 67.2 37 67.8 39 69" stroke="#7A818A" strokeWidth="1.4" fill="none" strokeLinecap="round" />
      <path d="M89 62 C85 61 82 62 80 63.5 M89.5 68 C86 67.2 83 67.8 81 69" stroke="#7A818A" strokeWidth="1.4" fill="none" strokeLinecap="round" />

      {/* white blaze and muzzle */}
      <path d="M60 46 C63 53 71 58 75 66 C78 74 73 86 60 86 C47 86 42 74 45 66 C49 58 57 53 60 46 Z" fill={`url(#muzzle-${uid})`} />

      {/* eyes */}
      <path d="M40 59 C43 53.5 51 53.5 54 59 C51 64 43 64 40 59 Z" fill="#C8C468" />
      <path d="M66 59 C69 53.5 77 53.5 80 59 C77 64 69 64 66 59 Z" fill="#C8C468" />
      <path d="M40 59 C43 53.5 51 53.5 54 59" stroke="#3B4046" strokeWidth="1.4" fill="none" strokeLinecap="round" />
      <path d="M66 59 C69 53.5 77 53.5 80 59" stroke="#3B4046" strokeWidth="1.4" fill="none" strokeLinecap="round" />
      <ellipse cx="47" cy="59" rx="1.6" ry="4" fill="#22262B" />
      <ellipse cx="73" cy="59" rx="1.6" ry="4" fill="#22262B" />
      <circle cx="48.6" cy="57" r="1.1" fill="#FFFFFF" />
      <circle cx="74.6" cy="57" r="1.1" fill="#FFFFFF" />

      {/* cheeks */}
      <ellipse cx="45" cy="72" rx="4.5" ry="2.6" fill="#E8A49C" opacity="0.32" />
      <ellipse cx="75" cy="72" rx="4.5" ry="2.6" fill="#E8A49C" opacity="0.32" />
      {/* nose and mouth */}
      <path d="M56.2 68.4 C56.2 67.2 63.8 67.2 63.8 68.4 C63.8 69.8 61.4 72.2 60 72.2 C58.6 72.2 56.2 69.8 56.2 68.4 Z" fill="#D98A8C" />
      <path d="M60 72.2 V74.6" stroke="#8E6A6C" strokeWidth="1.2" strokeLinecap="round" />
      <path d="M54.6 75.2 C56.6 77.4 59 76.8 60 74.6 C61 76.8 63.4 77.4 65.4 75.2" stroke="#8E6A6C" strokeWidth="1.2" fill="none" strokeLinecap="round" />
      {/* whiskers */}
      <g stroke="#B8BCC2" strokeWidth="0.9" strokeLinecap="round" opacity="0.9">
        <path d="M50 72 C42 70.5 34 70.5 24 72" fill="none" />
        <path d="M50 74.5 C42 74.5 34 76 25 79" fill="none" />
        <path d="M70 72 C78 70.5 86 70.5 96 72" fill="none" />
        <path d="M70 74.5 C78 74.5 86 76 95 79" fill="none" />
      </g>
    </g>
  );
}
